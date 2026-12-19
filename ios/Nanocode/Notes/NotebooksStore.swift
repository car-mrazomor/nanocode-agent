import SwiftUI
import Observation

/// One cell of an open notebook.
@Observable final class NBCell: Identifiable {
    var id: String
    var kind: String                       // code | markdown | raw
    var source: String
    var outputs: [JSON]
    var count: Int?
    init(_ j: JSON) {
        id = j.str("id") ?? nbNewId()
        kind = j.str("cell_type") ?? "code"
        if let s = j["source"] as? [String] { source = s.joined() } else { source = j.str("source") ?? "" }
        outputs = j.arr("outputs")
        count = (j["execution_count"] as? NSNumber)?.intValue
    }
    init(kind: String, source: String = "") { id = nbNewId(); self.kind = kind; self.source = source; outputs = []; count = nil }
}

func nbNewId() -> String { String(UInt32.random(in: .min ... .max), radix: 16) }

/// The notebook on screen (books.open).
@Observable final class NBDoc {
    var name: String
    var cells: [NBCell]
    var mtime: Double
    var kernel: JSON
    var python: JSON
    var jupyterClient: Bool
    init(_ j: JSON) {
        name = j.str("name") ?? ""
        cells = j.arr("cells").map(NBCell.init)
        mtime = j.num("mtime") ?? 0
        kernel = j.obj("kernel") ?? ["state": "off"]
        python = j.obj("python") ?? [:]
        jupyterClient = j.bool("jupyter_client")
    }
    var kernelState: String { kernel.str("state") ?? "off" }
}

struct NBItem: Identifiable { let name: String; let cells: Int; let updated: Double; let kernel: String; var id: String { name } }

/// The notebooks (the page's `books` state): the list in the pane, the open one in place of the chat, and runs.
@MainActor @Observable
final class NotebooksStore {
    let client: Client
    var toast: (String, Toast.Kind) -> Void = { _, _ in }
    var list: [NBItem] = []
    var loaded = false
    var open: NBDoc? = nil
    var sel = 0
    var editing: String? = nil              // the text cell being written (the others show their Markdown)
    var queued: Set<String> = []
    var runningId: String? = nil
    var setupBusy = false
    var setupNote: String? = nil
    private var known = ""
    private var timer: Task<Void, Never>? = nil
    private var saving: Task<Void, Never>? = nil
    private var chain: Task<Void, Never>? = nil

    init(client: Client) { self.client = client }

    static func path(_ name: String) -> String { "/v1/notebooks/" + (name.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? name) }

    func load() async {
        guard let j = try? await client.get("/v1/notebooks") else { return }
        list = j.arr("data").map { NBItem(name: $0.str("name") ?? "", cells: Int($0.num("cells") ?? 0), updated: $0.num("updated") ?? 0, kernel: $0.str("kernel") ?? "off") }
        loaded = true
    }

    func make(_ name: String) async -> Bool {
        let n = name.trimmingCharacters(in: .whitespaces).isEmpty ? "Untitled " + Date().formatted(.dateTime.month(.abbreviated).day()) : name
        do {
            let made = try await client.post("/v1/notebooks", ["name": n])
            await load()
            await openBook(made.str("name") ?? n)
            return true
        } catch { toast(error.localizedDescription, .error); return false }
    }

    private func sources(_ cells: [NBCell]) -> String { cells.map { $0.id + "\u{1}" + $0.kind + "\u{1}" + $0.source }.joined(separator: "\u{2}") }

    func openBook(_ name: String) async {
        let j: JSON
        do { j = try await client.get(Self.path(name)) } catch { toast(error.localizedDescription, .error); return }
        if let o = open, o.name != (j.str("name") ?? name) { await save() }
        let doc = NBDoc(j)
        open = doc; sel = 0; editing = nil; queued = []; runningId = nil; setupNote = nil
        known = sources(doc.cells)
    }

    func close() {
        guard open != nil else { return }
        Task { await save() }
        open = nil
    }

    // MARK: Editing

    func changed() {
        timer?.cancel()
        timer = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 700_000_000)
            if Task.isCancelled { return }
            await self?.save()
        }
    }

    func insert(at: Int, kind: String) {
        guard let b = open else { return }
        let c = NBCell(kind: kind)
        b.cells.insert(c, at: min(at, b.cells.count))
        sel = min(at, b.cells.count - 1); editing = c.id
        changed()
    }

    func move(_ i: Int, by: Int) {
        guard let b = open, b.cells.indices.contains(i + by) else { return }
        b.cells.swapAt(i, i + by)
        sel = i + by
        changed()
    }

    func flip(_ c: NBCell) {
        c.kind = c.kind == "code" ? "markdown" : "code"
        c.outputs = []; c.count = nil
        editing = c.id
        changed()
    }

    func remove(_ i: Int) {
        guard let b = open else { return }
        b.cells.remove(at: i)
        if b.cells.isEmpty { b.cells.append(NBCell(kind: "code")) }
        sel = min(i, b.cells.count - 1)
        changed()
    }

    /// Saving: a moment after the last change. A run put its outputs in meanwhile: saved again on top; the model
    /// changed it: its version is shown.
    func save() async {
        timer?.cancel(); timer = nil
        if let s = saving { await s.value }
        guard let b = open else { return }
        let src = sources(b.cells)
        if src == known { return }
        let task = Task { @MainActor in
            let body: () -> JSON = { ["cells": b.cells.map { ["id": $0.id, "cell_type": $0.kind, "source": $0.source] }, "mtime": b.mtime] }
            do {
                let saved = try await client.call("PUT", Self.path(b.name), body())
                b.mtime = saved.num("mtime") ?? b.mtime; known = src
            } catch {
                guard error.localizedDescription.contains("changed elsewhere") else { toast("Not saved: " + error.localizedDescription, .error); return }
                guard let now = try? await client.get(Self.path(b.name)) else { return }
                let fresh = NBDoc(now)
                if sources(fresh.cells) == known {
                    b.mtime = fresh.mtime
                    do { b.mtime = try await client.call("PUT", Self.path(b.name), body()).num("mtime") ?? b.mtime; known = src }
                    catch { toast("Not saved: " + error.localizedDescription, .error) }
                } else if open === b {
                    toast("The notebook was changed elsewhere: showing it as it is now", .warning)
                    b.cells = fresh.cells; b.mtime = fresh.mtime; b.kernel = fresh.kernel; known = sources(fresh.cells)
                }
            }
        }
        saving = task
        await task.value
        saving = nil
    }

    // MARK: Running: one run at a time; more wait their turn, shown [*].

    func run(_ ids: [String]) {
        guard let b = open else { return }
        let codeIds = ids.filter { id in b.cells.first { $0.id == id }?.kind == "code" }
        guard !codeIds.isEmpty else { return }
        queued.formUnion(codeIds)
        let previous = chain
        chain = Task { [weak self] in
            await previous?.value
            await self?.runNow(b, codeIds)
        }
    }

    func runAll() { run(open?.cells.filter { $0.kind == "code" }.map(\.id) ?? []) }

    private func runNow(_ b: NBDoc, _ ids: [String]) async {
        await save()
        let indices = ids.compactMap { id in b.cells.firstIndex { $0.id == id } }.filter { b.cells[$0].kind == "code" }
        guard !indices.isEmpty, open === b else { ids.forEach { queued.remove($0) }; return }
        b.kernel["state"] = b.kernelState == "idle" ? "busy" : "starting"
        defer {
            ids.forEach { queued.remove($0) }
            runningId = nil
            if b.kernelState == "busy" { b.kernel["state"] = "idle" }
            if loaded { Task { await load() } }
        }
        do {
            try await client.stream(Self.path(b.name) + "/run", ["cells": indices]) { [weak self] ev in
                guard let self else { return }
                let c = b.cells.first { $0.id == ev.str("id") }
                switch ev.str("event") {
                case "run.started":
                    var k = ev.obj("kernel") ?? [:]; k["state"] = "busy"; b.kernel = k
                    if ev["note"] != nil { self.toast("This notebook's kernel was shut down after a while unused: it's a new one, so variables from before are gone. Run all brings them back.", .warning) }
                case "cell.started":
                    if let c { self.runningId = c.id; self.queued.remove(c.id); c.outputs = [] }
                case "output":
                    guard let c, let o = ev.obj("output") else { break }
                    if o.str("output_type") == "stream", var last = c.outputs.last, last.str("output_type") == "stream", last.str("name") == o.str("name") {
                        last["text"] = (last.str("text") ?? "") + (o.str("text") ?? "")      // a print after a print: one block
                        c.outputs[c.outputs.count - 1] = last
                    } else { c.outputs.append(o) }
                case "cell.done":
                    if let c {
                        c.outputs = ev.arr("outputs")
                        c.count = (ev["execution_count"] as? NSNumber)?.intValue
                        if let err = ev.str("kernel_error") { c.outputs.append(["output_type": "error", "ename": "Kernel", "evalue": err, "traceback": []]) }
                    }
                    if let m = ev.num("mtime") { b.mtime = m }
                    self.runningId = nil
                case "run.completed":
                    if let m = ev.num("mtime") { b.mtime = m }
                    if let k = ev.obj("kernel") { b.kernel = k }
                default: break
                }
            }
        } catch {
            if b.kernelState == "starting" { b.kernel = ["state": "off"] }
            toast(error.localizedDescription, .error)
        }
    }

    /// interrupt, restart, shutdown
    func action(_ what: String) async {
        guard let b = open else { return }
        do {
            let view = try await client.post(Self.path(b.name) + "/" + what)
            if let k = view.obj("kernel") { b.kernel = k }
            if what == "shutdown" { toast("Kernel shut down: it starts again when you run a cell", .success) }
            if what == "restart" { for c in b.cells where c.kind == "code" { c.count = nil }; toast("A fresh kernel: run the cells again", .success) }
        } catch { toast(error.localizedDescription, .error) }
    }

    func delete() async {
        guard let b = open else { return }
        timer?.cancel(); known = sources(b.cells)
        do { try await client.call("DELETE", Self.path(b.name)); open = nil; await load(); toast("Deleted " + b.name, .success) }
        catch { toast(error.localizedDescription, .error) }
    }

    func rename(_ name: String) async {
        guard let b = open, !name.isEmpty, name != b.name else { return }
        await save()
        do { b.name = try await client.post(Self.path(b.name) + "/rename", ["name": name]).str("name") ?? name; await load() }
        catch { toast(error.localizedDescription, .error) }
    }

    func setup() async {
        guard let b = open else { return }
        setupBusy = true
        setupNote = "Installing with pip into " + (b.python.str("path") ?? "Python") + "… (a minute or two)"
        do {
            try await client.post("/v1/notebooks/setup", ["python": (b.python.str("path") as Any?) ?? NSNull()])
            toast("Jupyter is set up", .success)
            setupBusy = false; setupNote = nil
            await openBook(b.name)
        } catch {
            toast(error.localizedDescription, .error)
            setupBusy = false; setupNote = "Setup failed: " + error.localizedDescription
        }
    }

    func pythons() async -> [JSON] { (try? await client.get("/v1/notebooks/pythons"))?.arr("data") ?? [] }

    func choosePython(_ p: JSON) async {
        do {
            try await client.post("/v1/notebooks/python", ["path": p.bool("own") ? "nanocode" : (p.str("path") ?? "")])
            if let b = open { await openBook(b.name) }
        } catch { toast(error.localizedDescription, .error) }
    }

    /// The model changed or ran a notebook: the list, and the open one if it's that one, show it.
    func touched() async {
        if loaded { await load() }
        guard let b = open, timer == nil, saving == nil, runningId == nil, queued.isEmpty,
              let now = try? await client.get(Self.path(b.name)), open === b else { return }
        let fresh = NBDoc(now)
        if fresh.mtime != b.mtime { b.cells = fresh.cells; b.mtime = fresh.mtime; known = sources(fresh.cells) }
        b.kernel = fresh.kernel
    }
}
