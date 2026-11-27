import Foundation

// MARK: - Free-form JSON

/// Any JSON value. Used for parts of the engine output whose shape may grow
/// (summary, settings, unknown event fields) so new keys never break decoding.
public enum JSONValue: Codable, Hashable, Sendable {
    case null
    case bool(Bool)
    case number(Double)
    case string(String)
    case array([JSONValue])
    case object([String: JSONValue])

    public init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null; return }
        if let b = try? c.decode(Bool.self) { self = .bool(b); return }
        if let d = try? c.decode(Double.self) { self = .number(d); return }
        if let s = try? c.decode(String.self) { self = .string(s); return }
        if let a = try? c.decode([JSONValue].self) { self = .array(a); return }
        if let o = try? c.decode([String: JSONValue].self) { self = .object(o); return }
        self = .null
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        switch self {
        case .null: try c.encodeNil()
        case .bool(let b): try c.encode(b)
        case .number(let d):
            if d.rounded() == d, abs(d) < 9.0e15 { try c.encode(Int64(d)) } else { try c.encode(d) }
        case .string(let s): try c.encode(s)
        case .array(let a): try c.encode(a)
        case .object(let o): try c.encode(o)
        }
    }

    public subscript(key: String) -> JSONValue? {
        if case .object(let o) = self { return o[key] }
        return nil
    }

    public var string: String? {
        switch self {
        case .string(let s): return s
        case .number(let d): return d.rounded() == d ? String(Int64(d)) : String(d)
        case .bool(let b): return b ? "true" : "false"
        default: return nil
        }
    }

    public var double: Double? {
        switch self {
        case .number(let d): return d
        case .string(let s): return Double(s)
        case .bool(let b): return b ? 1 : 0
        default: return nil
        }
    }

    public var int: Int? {
        guard let d = double, d.isFinite, abs(d) < 9.0e18 else { return nil }
        return Int(d)
    }

    public var int64: Int64? {
        guard let d = double, d.isFinite, abs(d) < 9.0e18 else { return nil }
        return Int64(d)
    }

    public var bool: Bool? {
        switch self {
        case .bool(let b): return b
        case .number(let d): return d != 0
        case .string(let s): return ["true", "yes", "1"].contains(s.lowercased())
        default: return nil
        }
    }

    public var array: [JSONValue]? {
        if case .array(let a) = self { return a }
        return nil
    }

    public var object: [String: JSONValue]? {
        if case .object(let o) = self { return o }
        return nil
    }

    public var isNull: Bool {
        if case .null = self { return true }
        return false
    }

    /// Converts Foundation JSON (from JSONSerialization) into a JSONValue.
    public init(any value: Any?) {
        switch value {
        case nil: self = .null
        case let n as NSNumber:
            if CFGetTypeID(n) == CFBooleanGetTypeID() { self = .bool(n.boolValue) } else { self = .number(n.doubleValue) }
        case let s as String: self = .string(s)
        case let a as [Any]: self = .array(a.map { JSONValue(any: $0) })
        case let o as [String: Any]: self = .object(o.mapValues { JSONValue(any: $0) })
        default: self = .null
        }
    }
}

// MARK: - Tolerant decoding helpers

/// A coding key made from any string, so models can read snake_case keys
/// without a CodingKeys enum each.
public struct AnyKey: CodingKey, Hashable {
    public var stringValue: String
    public var intValue: Int?
    public init(_ string: String) { stringValue = string; intValue = nil }
    public init?(stringValue: String) { self.stringValue = stringValue; intValue = nil }
    public init?(intValue: Int) { stringValue = String(intValue); self.intValue = intValue }
}

/// Decodes (and so skips) any value. Used to step over a broken array element.
struct SkipValue: Decodable {
    init(from decoder: Decoder) throws {}
}

extension KeyedDecodingContainer where K == AnyKey {
    /// The value, or nil when it is missing, null or of another type.
    func opt<T: Decodable>(_ key: String, as type: T.Type = T.self) -> T? {
        let k = AnyKey(key)
        guard contains(k) else { return nil }
        return (try? decodeIfPresent(T.self, forKey: k)) ?? nil
    }

    func str(_ key: String) -> String? {
        let k = AnyKey(key)
        guard contains(k) else { return nil }
        if let s = (try? decodeIfPresent(String.self, forKey: k)) ?? nil { return s }
        if let i = (try? decodeIfPresent(Int64.self, forKey: k)) ?? nil { return String(i) }
        if let d = (try? decodeIfPresent(Double.self, forKey: k)) ?? nil { return String(d) }
        return nil
    }

    func int(_ key: String) -> Int? {
        let k = AnyKey(key)
        guard contains(k) else { return nil }
        if let i = (try? decodeIfPresent(Int.self, forKey: k)) ?? nil { return i }
        if let d = (try? decodeIfPresent(Double.self, forKey: k)) ?? nil, d.isFinite, abs(d) < 9.0e18 { return Int(d) }
        if let s = (try? decodeIfPresent(String.self, forKey: k)) ?? nil { return Int(s) }
        return nil
    }

    func int64(_ key: String) -> Int64? {
        let k = AnyKey(key)
        guard contains(k) else { return nil }
        if let i = (try? decodeIfPresent(Int64.self, forKey: k)) ?? nil { return i }
        if let d = (try? decodeIfPresent(Double.self, forKey: k)) ?? nil, d.isFinite, abs(d) < 9.0e18 { return Int64(d) }
        if let s = (try? decodeIfPresent(String.self, forKey: k)) ?? nil { return Int64(s) }
        return nil
    }

    func double(_ key: String) -> Double? {
        let k = AnyKey(key)
        guard contains(k) else { return nil }
        if let d = (try? decodeIfPresent(Double.self, forKey: k)) ?? nil { return d }
        if let s = (try? decodeIfPresent(String.self, forKey: k)) ?? nil { return Double(s) }
        return nil
    }

    func bool(_ key: String) -> Bool? {
        let k = AnyKey(key)
        guard contains(k) else { return nil }
        if let b = (try? decodeIfPresent(Bool.self, forKey: k)) ?? nil { return b }
        if let i = (try? decodeIfPresent(Int.self, forKey: k)) ?? nil { return i != 0 }
        if let s = (try? decodeIfPresent(String.self, forKey: k)) ?? nil { return ["true", "yes", "1"].contains(s.lowercased()) }
        return nil
    }

    /// An array where a broken element is skipped instead of failing the whole file.
    func array<T: Decodable>(_ key: String, of type: T.Type = T.self) -> [T] {
        let k = AnyKey(key)
        guard contains(k), var u = try? nestedUnkeyedContainer(forKey: k) else { return [] }
        var out: [T] = []
        if let n = u.count { out.reserveCapacity(n) }
        while !u.isAtEnd {
            if let v = try? u.decode(T.self) {
                out.append(v)
            } else if (try? u.decode(SkipValue.self)) == nil {
                break
            }
        }
        return out
    }

    /// A list of strings; numbers are turned into strings, anything else is skipped.
    func strings(_ key: String) -> [String] {
        array(key, of: LooseString.self).compactMap { $0.value }
    }

    /// An object whose values are decoded one by one (broken values are skipped).
    func dict<T: Decodable>(_ key: String, of type: T.Type = T.self) -> [String: T] {
        let k = AnyKey(key)
        guard contains(k), let nested = try? nestedContainer(keyedBy: AnyKey.self, forKey: k) else { return [:] }
        var out: [String: T] = [:]
        out.reserveCapacity(nested.allKeys.count)
        for key in nested.allKeys {
            if let v = try? nested.decode(T.self, forKey: key) { out[key.stringValue] = v }
        }
        return out
    }

    func json(_ key: String) -> JSONValue? {
        opt(key, as: JSONValue.self)
    }

    func jsonObject(_ key: String) -> [String: JSONValue] {
        json(key)?.object ?? [:]
    }
}

/// A string that also accepts a number (and gives nil for anything else).
struct LooseString: Decodable {
    let value: String?
    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if let s = try? c.decode(String.self) { value = s }
        else if let i = try? c.decode(Int64.self) { value = String(i) }
        else if let d = try? c.decode(Double.self) { value = String(d) }
        else { value = nil }
    }
}
