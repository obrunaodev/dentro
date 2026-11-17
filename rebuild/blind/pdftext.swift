import Foundation
import PDFKit
for path in CommandLine.arguments.dropFirst() {
 if let document = PDFDocument(url: URL(fileURLWithPath: path)) {
  var pages: [[String:Any]] = []
  for index in 0..<document.pageCount {
   pages.append(["page":index+1,"text":document.page(at:index)?.string ?? ""])
  }
  let data = try JSONSerialization.data(withJSONObject:pages, options:[.sortedKeys])
  try data.write(to:URL(fileURLWithPath:path+".json"))
 }
}
