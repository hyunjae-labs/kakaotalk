// Prints, as JSON, what can be read in one photo (its text, and the names of the things in it) or in one PDF.
// It uses only what macOS has built in, so nothing leaves the Mac.
//   read_media FILE
import AppKit
import PDFKit
import Vision

let most = 20_000  // characters
let sure = Float(0.4)  // of 164 telling names given with this much confidence to real chat photos, 154 were right
let end = Date(timeIntervalSinceNow: 120)

func text(in image: VNImageRequestHandler, and other: VNRequest...) throws -> String {
  let words = VNRecognizeTextRequest()
  let known = try words.supportedRecognitionLanguages()
  words.recognitionLanguages = ["ko-KR", "en-US"].filter(known.contains)
  try image.perform([words] + other)
  return (words.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
}

/// The text of a PDF. A page that is only a picture (a scan) is read like a photo, as many as there are in 2 minutes.
func text(in pdf: PDFDocument) throws -> String {
  var all = ""
  for i in 0..<pdf.pageCount where all.count < most {
    try autoreleasepool {
      guard let page = pdf.page(at: i) else { return }
      all += (page.string ?? "") + "\n"
      let paper = page.bounds(for: .cropBox).size
      let scan = (page.string ?? "").filter({ !$0.isWhitespace }).count < 20
      if scan && Date() < end {
        let zoom = 2400 / max(paper.width, paper.height)
        let picture = page.thumbnail(of: CGSize(width: paper.width * zoom, height: paper.height * zoom), for: .cropBox)
        if let image = picture.cgImage(forProposedRect: nil, context: nil, hints: nil) {
          all += try text(in: VNImageRequestHandler(cgImage: image)) + "\n"
        }
      }
    }
  }
  return all
}

do {
  let file = URL(fileURLWithPath: CommandLine.arguments[1])
  var found: [String: Any] = [:]
  if let pdf = PDFDocument(url: file) {
    found = ["text": String(try text(in: pdf).prefix(most)), "things": []]
  } else {
    let scene = VNClassifyImageRequest()
    found["text"] = String(try text(in: VNImageRequestHandler(url: file), and: scene).prefix(most))
    found["things"] = (scene.results ?? []).filter { $0.confidence >= sure }.map(\.identifier)
  }
  FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: found))
} catch {
  FileHandle.standardError.write(error.localizedDescription.data(using: .utf8)!)
  exit(1)
}
