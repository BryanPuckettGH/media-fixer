import CoreGraphics
import Foundation
import ImageIO
import Observation

/// Warm up or reset the shared poster thumbnail cache.
///
/// Thumbnails are made with ImageIO (`CGImageSourceCreateThumbnailAtIndex`, longest edge 600 px)
/// on a small background queue (4 at a time, so a slow network drive is never flooded), and kept in
/// an `NSCache` that empties itself under memory pressure. Files that are missing or unreadable are
/// remembered for 20 seconds, then retried.
public enum PosterThumbnailCache {
    /// Decodes the given poster files into the cache (for example before showing a wall).
    /// Returns when every file has been tried; cancelling the calling task stops the remaining work.
    public static func preload(_ files: [URL]) async {
        await withTaskGroup(of: Void.self) { group in
            for file in Set(files) {
                group.addTask { _ = await ThumbnailLoader.shared.thumbnail(for: file) }
            }
        }
    }

    /// Forgets one file's thumbnail, e.g. after the app wrote a new `poster.jpg`. Visible posters reload.
    public static func remove(_ file: URL) {
        ThumbnailLoader.shared.remove(file)
    }

    /// Forgets every thumbnail. Visible posters reload.
    public static func removeAll() {
        ThumbnailLoader.shared.removeAll()
    }
}

/// Bumped whenever cached thumbnails are dropped, so visible cards reload their artwork.
@Observable
final class ThumbnailInvalidation {
    static let shared = ThumbnailInvalidation()
    private(set) var generation = 0

    func bump() {
        if Thread.isMainThread {
            generation &+= 1
        } else {
            DispatchQueue.main.async { self.generation &+= 1 }
        }
    }
}

/// Decodes and caches poster thumbnails. Never reads a file on the caller's thread.
final class ThumbnailLoader: @unchecked Sendable {
    static let shared = ThumbnailLoader()

    /// Longest edge of a thumbnail in pixels (a 2:3 poster becomes 400 × 600).
    let maxPixelSize = 600
    /// How long a failed lookup is remembered before the file is tried again.
    let retryInterval: TimeInterval = 20

    private final class Entry {
        let image: CGImage?
        let created = Date()
        init(_ image: CGImage?) { self.image = image }
    }

    private let cache = NSCache<NSURL, Entry>()
    private let queue = OperationQueue()

    init() {
        cache.name = "PosterWall.thumbnails"
        cache.countLimit = 1_200
        cache.totalCostLimit = 256 * 1024 * 1024
        queue.name = "PosterWall.thumbnails"
        queue.maxConcurrentOperationCount = 4
        queue.qualityOfService = .userInitiated
    }

    /// Pure in-memory lookup (safe to call from `body`): no file-system access at all.
    func cachedImage(for url: URL) -> CGImage? {
        cache.object(forKey: url as NSURL)?.image
    }

    /// Returns the thumbnail for `url`, decoding it on the background queue if needed.
    /// Returns `nil` for missing/unreadable files or when the calling task is cancelled
    /// (e.g. the cell scrolled away before its turn came).
    func thumbnail(for url: URL) async -> CGImage? {
        let key = url as NSURL
        if let entry = cache.object(forKey: key) {
            if let image = entry.image { return image }
            if Date().timeIntervalSince(entry.created) < retryInterval { return nil }
        }
        if Task.isCancelled { return nil }

        let request = ResumeOnce()
        let maxPixelSize = self.maxPixelSize
        return await withTaskCancellationHandler {
            await withCheckedContinuation { (continuation: CheckedContinuation<CGImage?, Never>) in
                guard request.install(continuation) else { return } // cancelled already: resumed with nil
                queue.addOperation {
                    // Skip the (possibly slow) read when the cell has gone away while queued.
                    guard request.isPending else { return }
                    let image = ThumbnailLoader.decode(url, maxPixelSize: maxPixelSize)
                    ThumbnailLoader.shared.store(image, for: key)
                    request.resume(image)
                }
            }
        } onCancel: {
            request.resume(nil)
        }
    }

    func remove(_ url: URL) {
        cache.removeObject(forKey: url as NSURL)
        ThumbnailInvalidation.shared.bump()
    }

    func removeAll() {
        cache.removeAllObjects()
        ThumbnailInvalidation.shared.bump()
    }

    private func store(_ image: CGImage?, for key: NSURL) {
        let cost = image.map { $0.bytesPerRow * $0.height } ?? 256
        cache.setObject(Entry(image), forKey: key, cost: cost)
    }

    /// ImageIO thumbnail: decodes straight to a small bitmap (JPEGs use fast sub-sampled decoding),
    /// honours EXIF orientation and decodes now, on this background thread, not lazily at draw time.
    static func decode(_ url: URL, maxPixelSize: Int) -> CGImage? {
        let sourceOptions = [kCGImageSourceShouldCache: false] as CFDictionary
        guard let source = CGImageSourceCreateWithURL(url as CFURL, sourceOptions),
              CGImageSourceGetCount(source) > 0
        else { return nil }
        let options = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceThumbnailMaxPixelSize: maxPixelSize,
        ] as [CFString: Any] as CFDictionary
        return CGImageSourceCreateThumbnailAtIndex(source, 0, options)
    }
}

/// Lock-guarded bridge between a queued operation and a continuation that is resumed exactly once,
/// whichever comes first: the decoded image, or cancellation.
private final class ResumeOnce: @unchecked Sendable {
    private let lock = NSLock()
    private var continuation: CheckedContinuation<CGImage?, Never>?
    private var finished = false

    /// Stores the continuation. If the request was cancelled first, resumes it with `nil` at once
    /// and returns `false`.
    func install(_ continuation: CheckedContinuation<CGImage?, Never>) -> Bool {
        lock.lock()
        if finished {
            lock.unlock()
            continuation.resume(returning: nil)
            return false
        }
        self.continuation = continuation
        lock.unlock()
        return true
    }

    var isPending: Bool {
        lock.lock()
        defer { lock.unlock() }
        return !finished
    }

    func resume(_ image: CGImage?) {
        lock.lock()
        if finished {
            lock.unlock()
            return
        }
        finished = true
        let continuation = self.continuation
        self.continuation = nil
        lock.unlock()
        continuation?.resume(returning: image)
    }
}
