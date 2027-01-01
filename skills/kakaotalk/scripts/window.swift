// Works KakaoTalk's window, through macOS's Accessibility: nothing else can send without a sign-in of its own.
//   window rooms N                   the first N rooms of the list, as JSON: [{"title": ..., "last": ...}]
//   window send name|last ROW TITLE LAST NAME [FILE ...]
//                                    open the room in that row of the list if it is still called so (`last`: others are too, so
//                                    its last message has to be the same as well), and send the text from the input, then the
//                                    files. NAME: what its window may be called instead of TITLE
//                                    The input: a line with the length of the text in bytes, then the text. It says `sent` when
//                                    KakaoTalk has taken everything, which is before an upload ends. The chat is closed only
//                                    after the line `close`; when the input ends without it, the chat stays open
// Exit code 0: done. 1: nothing was sent, and why. 3: something went wrong after the first part was sent.
import AppKit
import ApplicationServices

func attr(_ e: AXUIElement, _ name: String) -> AnyObject? {
    var value: AnyObject?
    AXUIElementCopyAttributeValue(e, name as CFString, &value)
    return value
}
func text(_ e: AXUIElement, _ name: String) -> String { attr(e, name) as? String ?? "" }
func children(_ e: AXUIElement) -> [AXUIElement] { attr(e, "AXChildren") as? [AXUIElement] ?? [] }
func element(_ e: AXUIElement, _ name: String) -> AXUIElement? {
    guard let found = attr(e, name), CFGetTypeID(found) == AXUIElementGetTypeID() else { return nil }
    return (found as! AXUIElement)
}
func isRole(_ e: AXUIElement, _ role: String) -> Bool { text(e, "AXRole") == role }
@discardableResult func press(_ e: AXUIElement) -> Bool { AXUIElementPerformAction(e, "AXPress" as CFString) == .success }
@discardableResult func set(_ e: AXUIElement, _ name: String, _ value: CFTypeRef) -> Bool {
    AXUIElementSetAttributeValue(e, name as CFString, value) == .success
}
/// All elements of a role below this one; the rows of a list are not looked into.
func all(_ role: String, in top: AXUIElement, depth: Int = 6) -> [AXUIElement] {
    guard depth > 0 else { return [] }
    return children(top).flatMap { child -> [AXUIElement] in
        if isRole(child, role) { return [child] }
        return isRole(child, "AXRow") || isRole(child, "AXCell") ? [] : all(role, in: child, depth: depth - 1)
    }
}
func wait<T>(_ seconds: Double, for found: () -> T?) -> T? {
    let end = Date().addingTimeInterval(seconds)
    repeat {
        if let it = found() { return it }
        usleep(100_000)
    } while Date() < end
    return nil
}
var sentSomething = false
func fail(_ why: String) -> Never {
    print(why)
    exit(sentSomething ? 3 : 1)
}

let asked = CommandLine.arguments
guard AXIsProcessTrustedWithOptions([kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary) else {
    fail(
        "macOS has to be told once that this may use KakaoTalk's window: the user has to turn on the program that Claude runs "
            + "in (Terminal, iTerm or Claude) in System Settings > Privacy & Security > Accessibility. Then send again"
    )
}
guard let kakao = NSRunningApplication.runningApplications(withBundleIdentifier: "com.kakao.KakaoTalkMac").first else {
    fail("KakaoTalk is not running")
}
let app = AXUIElementCreateApplication(kakao.processIdentifier)
AXUIElementSetMessagingTimeout(app, 5)
func windows() -> [AXUIElement] { attr(app, "AXWindows") as? [AXUIElement] ?? [] }
func isMain(_ w: AXUIElement) -> Bool { text(w, "AXIdentifier") == "Main Window" }

/// The main window with the list of rooms. It may be closed, on another tab, or show only what was searched.
func list() -> AXUIElement {
    if !windows().contains(where: isMain) {
        let open = Process()
        open.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        open.arguments = ["-a", "KakaoTalk"]
        try? open.run()
        open.waitUntilExit()
    }
    guard let main = wait(5, for: { windows().first(where: isMain) }) else {
        fail("KakaoTalk shows no window with the rooms: it may be signed out or locked")
    }
    for field in children(main) where isRole(field, "AXTextField") && !text(field, "AXValue").isEmpty {
        if let clear = children(field).last { press(clear) }  // an earlier search hides all other rooms
        usleep(400_000)
    }
    func onRooms() -> AXUIElement? {
        // only this tab has the list of folders above the rooms
        all("AXList", in: main, depth: 3).isEmpty ? nil : all("AXTable", in: main, depth: 3).first
    }
    for tab in ["chatrooms", "friends", "chatrooms"] {
        if let table = onRooms() { return table }
        if let button = children(main).first(where: { text($0, "AXIdentifier") == tab }) { press(button) }
        usleep(700_000)
    }
    guard let table = onRooms() else { fail("KakaoTalk does not show the list of rooms") }
    return table
}
func rows(_ table: AXUIElement) -> [AXUIElement] { attr(table, "AXRows") as? [AXUIElement] ?? [] }
func room(_ row: AXUIElement) -> (title: String, last: String) {
    let parts = children(row).flatMap(children)
    let title = parts.first { isRole($0, "AXStaticText") && text($0, "AXIdentifier") != "Count Label" }
    let last = parts.filter { isRole($0, "AXScrollArea") }.flatMap(children).first { isRole($0, "AXTextArea") }
    return (title.map { text($0, "AXValue") } ?? "", last.map { text($0, "AXValue") } ?? "")
}

// ---- which one it is: only words and numbers, so the tests can try it without KakaoTalk
/// The row of the room. A new message may have moved it in the list since that was read, but not far.
func rowOf(_ rooms: [(title: String, last: String)], near number: Int, title: String, last: String, byLast: Bool) -> Int? {
    let fits = rooms.indices.filter {
        abs($0 - number) <= 15 && rooms[$0].title == title && (!byLast || rooms[$0].last == last)
    }
    return fits.count == 1 ? fits[0] : nil
}
/// The window of the room, after the return key. A new one takes a moment, and one that was open before can be of another
/// room with the same name: it is the right one only if nothing new came, no other fits, and it came to the front by this.
func chatOf(_ chats: [(name: String, isNew: Bool, cameToFront: Bool)], names: [String], waited: Bool) -> Int? {
    let fits = chats.indices.filter { !chats[$0].name.isEmpty && names.contains(chats[$0].name) }
    let new = fits.filter { chats[$0].isNew }
    if !new.isEmpty { return new.count == 1 ? new[0] : nil }
    guard waited, !chats.contains(where: { $0.isNew }), fits.count == 1, chats[fits[0]].cameToFront else { return nil }
    return fits[0]
}
// ---- end of that

if asked.count == 3, asked[1] == "rooms", let most = Int(asked[2]) {
    let shown = rows(list()).prefix(most).map { row -> [String: String] in
        let (title, last) = room(row)
        return ["title": title, "last": last]
    }
    print(String(data: try JSONSerialization.data(withJSONObject: shown), encoding: .utf8)!)
    exit(0)
}
guard asked.count >= 7, asked[1] == "send", ["name", "last"].contains(asked[2]), let number = Int(asked[3]) else {
    fail("window: not a command")
}
let byLast = asked[2] == "last", title = asked[4], last = asked[5], names = [title, asked[6]]
let files = asked.dropFirst(7).map { URL(fileURLWithPath: $0) }
func bytes(_ most: Int, line: Bool = false) -> Data {
    var got = Data(), one: UInt8 = 0
    while got.count < most, read(0, &one, 1) == 1, !(line && one == 10) { got.append(one) }
    return got
}
func inputLine() -> String { String(data: bytes(100, line: true), encoding: .utf8) ?? "" }
let message = String(data: bytes(Int(inputLine()) ?? 0), encoding: .utf8) ?? ""

let front = NSWorkspace.shared.frontmostApplication
func returnKey() {
    for down in [true, false] {
        CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: down)?.postToPid(kakao.processIdentifier)
        usleep(30_000)
    }
}
func toFront(_ window: AXUIElement) {
    kakao.activate(options: [])
    set(app, "AXFrontmost", kCFBooleanTrue)
    AXUIElementPerformAction(window, "AXRaise" as CFString)
    usleep(300_000)
}

// 1. The room.
let moved = "the room moved in KakaoTalk's list in the meantime: send again"
let table = list(), before = windows()
let near = Array(rows(table).prefix(max(0, number) + 16)), first = max(0, number - 15)
guard first < near.count,
    let place = rowOf(near[first...].map(room), near: number - first, title: title, last: last, byLast: byLast)
else { fail(moved) }
let row = near[first + place]
if let main = before.first(where: isMain) { toFront(main) }
guard set(row, "AXSelected", kCFBooleanTrue) || set(table, "AXSelectedRows", [row] as CFArray) else {
    fail("the room could not be chosen in KakaoTalk's list")
}
set(table, "AXFocused", kCFBooleanTrue)
usleep(150_000)
guard rowOf([room(row)], near: 0, title: title, last: last, byLast: byLast) != nil else { fail(moved) }
let inFront = element(app, "AXFocusedWindow")
returnKey()

/// The windows of chats. A hint that KakaoTalk shows over its list counts as a window too, but cannot be closed.
func chatWindows() -> [AXUIElement] { windows().filter { !isMain($0) && element($0, "AXCloseButton") != nil } }
func opened(waited: Bool) -> AXUIElement? {
    let chats = chatWindows(), focused = element(app, "AXFocusedWindow")
    let shown = chats.map { w -> (name: String, isNew: Bool, cameToFront: Bool) in
        let cameToFront = focused.map { CFEqual($0, w) } ?? false && !(inFront.map { CFEqual($0, w) } ?? true)
        return (text(w, "AXTitle"), !before.contains { CFEqual($0, w) }, cameToFront)
    }
    return chatOf(shown, names: names, waited: waited).map { chats[$0] }
}
let sameNameOpen = before.contains { !isMain($0) && names.contains(text($0, "AXTitle")) }
guard let chat = wait(sameNameOpen ? 3 : 8, for: { opened(waited: false) }) ?? opened(waited: true) else {
    let others = chatWindows().filter { w in !before.contains { CFEqual($0, w) } }
    others.compactMap { element($0, "AXCloseButton") }.forEach { press($0) }
    if !others.isEmpty { fail("another room opened, and was closed") }
    fail(
        sameNameOpen
            ? "a chat with this name was open already, and it is not certain that it is the right one: the user has to close "
                + "that chat's window. Then send again"
            : "the room did not open: something may lie over KakaoTalk"
    )
}
let wasOpen = before.contains { CFEqual($0, chat) }

func back() {
    if let front, front.processIdentifier != kakao.processIdentifier { front.activate(options: []) }
}
let cancels = ["취소", "Cancel", "キャンセル"]
/// Whether the window is open. While KakaoTalk is too busy to say so, it counts as open.
func isThere(_ w: AXUIElement) -> Bool {
    guard let now = attr(app, "AXWindows") as? [AXUIElement] else { return true }
    return now.contains { CFEqual($0, w) }
}
/// Close the chat. While something is still being sent, KakaoTalk asks whether to close it all the same: that is always
/// cancelled, because closing would stop the upload.
func closed() -> Bool {
    guard !wasOpen, isThere(chat) else { return true }
    guard let close = element(chat, "AXCloseButton") else { return false }
    let others = windows()
    press(close)
    func question() -> AXUIElement? {
        children(chat).first { isRole($0, "AXSheet") } ?? windows().first { w in !others.contains { CFEqual($0, w) } }
    }
    _ = wait(2, for: { !isThere(chat) || question() != nil ? true : nil })
    if let asks = question() {
        let no = element(asks, "AXCancelButton") ?? all("AXButton", in: asks).first { cancels.contains(text($0, "AXTitle")) }
        if let no { press(no) }
        return false
    }
    return !isThere(chat)
}
func giveUp(_ why: String) -> Never {
    if sentSomething {
        back()
        fail(why + ". Its chat was left open, because what was sent before that may still be on its way")
    }
    _ = closed()
    back()
    fail(why)
}

// 2. The text goes in as a whole, so its line breaks do not send it.
/// The chat can show a notice in a text area too, such as the one about strangers in the room. Only the field can be changed.
func isField(_ e: AXUIElement) -> Bool {
    var can: DarwinBoolean = false
    return attr(e, "AXEnabled") as? Bool ?? true
        && AXUIElementIsAttributeSettable(e, "AXValue" as CFString, &can) == .success && can.boolValue
}
guard let input = wait(4, for: { all("AXTextArea", in: chat).last(where: isField) }) else {
    giveUp("this room takes no messages")
}
let left = text(input, "AXValue")
guard left.isEmpty else { giveUp("something that the user has not sent yet is in the text field of this room") }
toFront(chat)
set(input, "AXFocused", kCFBooleanTrue)
if !message.isEmpty {
    guard set(input, "AXValue", message as CFString), wait(2, for: { text(input, "AXValue") == message ? true : nil }) != nil else {
        set(input, "AXValue", "" as CFString)
        giveUp("the text could not be put into KakaoTalk")
    }
    returnKey()
    sentSomething = true
    if wait(1.5, for: { text(input, "AXValue").isEmpty ? true : nil }) == nil {
        let names = ["전송", "Send", "送信"]
        if let send = all("AXButton", in: chat).first(where: { names.contains(text($0, "AXTitle")) }) { press(send) }
        if wait(2, for: { text(input, "AXValue").isEmpty ? true : nil }) == nil {
            set(input, "AXValue", "" as CFString)
            sentSomething = false
            giveUp("KakaoTalk did not take the text: it was taken out of the field again")
        }
    }
}

// 3. Files go in like something copied in Finder; KakaoTalk then asks in a sheet.
func pasteItem() -> AXUIElement? {
    guard let bar = element(app, "AXMenuBar") else { return nil }
    return children(bar).flatMap(children).flatMap(children).first {
        text($0, "AXMenuItemCmdChar").uppercased() == "V" && (attr($0, "AXMenuItemCmdModifiers") as? Int ?? 0) == 0
    }
}
if !files.isEmpty {
    let board = NSPasteboard.general
    let kept = (board.pasteboardItems ?? []).map { old -> NSPasteboardItem in
        let copy = NSPasteboardItem()
        for type in old.types { if let data = old.data(forType: type) { copy.setData(data, forType: type) } }
        return copy
    }
    func giveBack() {
        board.clearContents()
        if !kept.isEmpty { board.writeObjects(kept) }
    }
    func isPhoto(_ url: URL) -> Bool { NSImage(contentsOf: url) != nil && url.pathExtension.lowercased() != "pdf" }
    let photos = files.filter(isPhoto), others = files.filter { !isPhoto($0) }
    for group in (photos.isEmpty ? [] : [photos]) + others.map({ [$0] }) {
        toFront(chat)
        set(input, "AXFocused", kCFBooleanTrue)
        board.clearContents()
        board.writeObjects(group.map { $0 as NSURL })
        guard let paste = pasteItem(), press(paste) else { giveBack(); giveUp("KakaoTalk's menu could not be used") }
        func sheet() -> AXUIElement? { children(chat).first { isRole($0, "AXSheet") } }
        guard let question = wait(8, for: sheet) else {
            giveBack()
            set(input, "AXValue", "" as CFString)
            giveUp("KakaoTalk did not take the file \(group[0].lastPathComponent)")
        }
        let buttons = all("AXButton", in: question)
        let send = element(question, "AXDefaultButton")
            ?? buttons.first { text($0, "AXTitle").contains(String(group.count)) && !cancels.contains(text($0, "AXTitle")) }
        guard let send else {
            buttons.first { cancels.contains(text($0, "AXTitle")) }.map { _ = press($0) }
            giveBack()
            giveUp("KakaoTalk asked something unexpected about the file, and it was cancelled")
        }
        press(send)
        sentSomething = true
        if wait(30, for: { sheet() == nil ? true : nil }) == nil { giveBack(); giveUp("KakaoTalk still asks about the file") }
        usleep(500_000)
    }
    giveBack()
}

// 4. The chat stays open until everything has arrived: only KakaoTalk's messages tell that, and sending.py looks there.
back()
print("sent")
fflush(stdout)
guard inputLine() == "close" else { fail("its chat was left open") }
for _ in 0..<20 {
    if closed() {
        print("done")
        exit(0)
    }
    sleep(3)
}
fail("its chat was left open, because KakaoTalk says that something is still being sent")
