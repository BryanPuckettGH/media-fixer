import PlexFixerKit
import SwiftUI

/// TV "Needs Attention": every operation the engine marked "review" (it never does
/// these on its own), grouped by why, each with an approve tick. Approved items are
/// done by the next "Fix" (`tv apply --approve FILE`); the rest stay as they are.
struct TVAttentionView: View {
    @Environment(AppModel.self) private var model
    @Bindable var store: TVFeatureStore
    @State private var sel: Set<String> = []

    var body: some View {
        Group {
            if let tv = model.report?.tv {
                content(plan: tv.plan)
            } else {
                EmptyStateView(symbol: "tv", title: String(localized: "This is a movie library"), message: String(localized: "Scan a TV Shows folder to see this."))
            }
        }
        .onAppear { store.sync(with: model) }
        .onChange(of: model.report?.id) { store.sync(with: model) }
    }

    @ViewBuilder private func content(plan: TVPlan) -> some View {
        let groups = plan.reviewGroups
        if groups.isEmpty {
            EmptyStateView(symbol: "checkmark.circle", title: String(localized: "Nothing needs a look"),
                           message: String(localized: "Every change in this plan is one Media Fixer is sure about."))
        } else {
            let all = groups.flatMap(\.items)
            let approved = all.filter { store.isApproved($0.approvalKey) }.count
            VStack(spacing: 0) {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(all.count == 1 ? "1 item needs a look" : "\(all.count.formatted()) items need a look").font(.headline)
                        Text("Media Fixer never does these on its own. Tick the ones that are right; the rest stay as they are.")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Text("\(approved.formatted()) approved").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                    Button("Approve All") { store.setApproved(all.map(\.approvalKey), true) }
                        .disabled(approved == all.count)
                    Button("Approve None") { store.setApproved(all.map(\.approvalKey), false) }
                        .disabled(approved == 0)
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 8)
                Divider()
                List(selection: $sel) {
                    ForEach(groups) { group in
                        let rows = group.items.filter(matches)
                        if !rows.isEmpty {
                            Section {
                                Text(group.kind.detail).font(.caption).foregroundStyle(.secondary)
                                ForEach(rows) { item in
                                    ReviewItemRow(item: item, store: store).tag(item.main.src ?? item.approvalKey)
                                }
                            } header: {
                                Label("\(group.kind.title) (\(group.items.count.formatted()))", systemImage: group.kind.symbol)
                            }
                        }
                    }
                }
                .listStyle(.inset)
                .fileSelection(sel, visible: Set(groups.flatMap { $0.items.filter(matches).map { $0.main.src ?? $0.approvalKey } }))
            }
        }
    }

    private func matches(_ item: TVReviewItem) -> Bool {
        SearchKey.matches(SearchKey.make(item.operations.compactMap(\.src) + [item.approvalKey]), query: model.search)
    }
}

private struct ReviewItemRow: View {
    @Environment(AppModel.self) private var model
    let item: TVReviewItem
    @Bindable var store: TVFeatureStore

    var body: some View {
        let main = item.main
        HStack(alignment: .top, spacing: 10) {
            IncludeToggle(isOn: store.binding(for: item.approvalKey),
                          help: item.kind == .duplicate
                            ? String(localized: "Ticked: this copy goes to the holding folder. Unticked: it stays where it is.")
                            : String(localized: "Ticked: approved, it is done with the other changes. Unticked: left as it is."))
            VStack(alignment: .leading, spacing: 3) {
                if main.op == "move", let src = main.src, let dst = main.dst {
                    BeforeAfter(before: src, after: dst)
                } else {
                    PathText(path: main.src ?? item.approvalKey, font: .callout)
                    if main.op == "to_holding" {
                        Text("Goes to the holding folder").font(.caption).foregroundStyle(.secondary)
                    }
                }
                if !item.reason.isEmpty {
                    Text(item.reason).font(.caption).foregroundStyle(.orange)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if item.operations.count > 1 {
                    Text(item.operations.count == 2 ? "1 more file goes along with it"
                         : "\((item.operations.count - 1).formatted()) more files go along with it")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            Spacer()
            Text(Format.bytes(item.sizeBytes)).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
        }
        .padding(.vertical, 2)
        .opacity(store.isApproved(item.approvalKey) ? 1 : 0.75)
        .removedStyle(main.src ?? "", model: model)
    }
}
