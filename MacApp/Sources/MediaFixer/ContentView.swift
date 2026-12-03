import PlexFixerKit
import SwiftUI

struct ContentView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.openWindow) private var openWindow
    @Environment(\.openSettings) private var openSettings

    var body: some View {
        @Bindable var model = model
        ZStack {
            switch model.screen {
            case .welcome: WelcomeView()
            case .working: WorkingView()
            case .results: ResultsView()
            case .success: SuccessView()
            }
            if model.loadingReport {
                ProgressView("Opening the report…")
                    .padding(24)
                    .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14))
            }
        }
        .animation(.easeInOut(duration: 0.2), value: model.screen)
        .onAppear {
            model.openWindowAction = { id in openWindow(id: id) }
            model.openSettingsAction = { openSettings() }
        }
        .overlay(alignment: .bottom) { ToastView() }
        .sheet(item: $model.activeSheet, onDismiss: {
            Task { @MainActor in
                try? await Task.sleep(nanoseconds: 350_000_000)
                model.presentPendingSheets()
            }
        }) { sheet in
            switch sheet {
            case .confirm(let kind): ConfirmFixSheet(kind: kind)
            case .ffprobeMissing(let library, let type): FFprobeMissingSheet(library: library, type: type)
            case .outcome(let o): OutcomeSheet(outcome: o)
            case .preview(let p): PreviewSheet(preview: p)
            case .confirmUndo(let run): ConfirmUndoSheet(run: run)
            case .setup: SetupSheet()
            case .targetPicker: TargetPickerView(isFirstLaunch: true)
            }
        }
        .alert(item: $model.alert) { info in
            if let log = info.logURL {
                return Alert(title: Text(info.title), message: Text(info.message),
                             primaryButton: .default(Text("OK")),
                             secondaryButton: .default(Text("Show Details")) { model.openLog(log) })
            }
            return Alert(title: Text(info.title), message: Text(info.message), dismissButton: .default(Text("OK")))
        }
        .onDrop(of: [.fileURL], isTargeted: nil) { providers in
            guard !model.isBusy, let provider = providers.first else { return false }
            _ = provider.loadObject(ofClass: URL.self) { url, _ in
                guard let url else { return }
                Task { @MainActor in
                    let fm = FileManager.default
                    if url.pathExtension == "json" || fm.fileExists(atPath: url.appendingPathComponent("plan.json").path)
                        || fm.fileExists(atPath: url.appendingPathComponent("tv-plan.json").path) {
                        await model.openReport(at: url)
                    } else {
                        model.setChosenFolder(url)
                    }
                }
            }
            return true
        }
    }
}

struct ToastView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        if let text = model.toast {
            Label(text, systemImage: "info.circle.fill")
                .font(.callout.weight(.medium))
                .padding(.horizontal, 16)
                .padding(.vertical, 10)
                .background(.thickMaterial, in: Capsule())
                .shadow(radius: 8, y: 3)
                .padding(.bottom, 24)
                .transition(.move(edge: .bottom).combined(with: .opacity))
                .task(id: text) {
                    try? await Task.sleep(nanoseconds: 4_000_000_000)
                    if model.toast == text { withAnimation { model.toast = nil } }
                }
                .onTapGesture { model.toast = nil }
        }
    }
}
