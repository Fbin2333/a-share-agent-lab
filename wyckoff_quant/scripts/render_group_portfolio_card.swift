#!/usr/bin/swift

import AppKit
import Foundation

struct PositionRow: Decodable {
    let symbol: String
    let name: String
    let quantity: Int
    let sellable_quantity: Int
    let t1_blocked_quantity: Int
    let avg_cost: Double
    let latest_price: Double
    let unrealized_pnl: Double
    let unrealized_return_pct: Double
}

struct StrategyRow: Decodable {
    let agent_id: String
    let codename: String
    let strategy_name: String
    let market_value: Double
    let cash: Double
    let total_pnl: Double
    let principal_return_pct: Double
    let daily_pnl: Double
    let daily_pnl_note: String
    let positions: [PositionRow]
}

struct BookRow: Decodable {
    let strategy_count: Int
    let principal_total: Double
    let equity: Double
    let total_pnl: Double
    let principal_return_pct: Double
    let daily_pnl: Double
}

struct Snapshot: Decodable {
    let trade_date: String
    let phase_label: String
    let generated_at: String
    let book: BookRow
    let strategies: [StrategyRow]
}

func money(_ value: Double) -> String {
    return String(format: "%,.2f", value)
}

func signedMoney(_ value: Double) -> String {
    return String(format: "%+,.2f", value)
}

func percent(_ value: Double) -> String {
    return String(format: "%+.2f%%", value)
}

func trim(_ value: String, limit: Int) -> String {
    if value.count <= limit { return value }
    return String(value.prefix(limit - 1)) + "…"
}

func valueColor(_ value: Double) -> NSColor {
    if value > 0 { return NSColor(calibratedRed: 0.71, green: 0.14, blue: 0.09, alpha: 1.0) }
    if value < 0 { return NSColor(calibratedRed: 0.09, green: 0.33, blue: 0.83, alpha: 1.0) }
    return NSColor(calibratedWhite: 0.2, alpha: 1.0)
}

func font(_ size: CGFloat, weight: NSFont.Weight = .regular, mono: Bool = false) -> NSFont {
    if mono, let f = NSFont.monospacedDigitSystemFont(ofSize: size, weight: weight) as NSFont? {
        return f
    }
    if let f = NSFont(name: "PingFang SC", size: size) {
        return NSFontManager.shared.convert(f, toHaveTrait: weight == .bold ? .boldFontMask : [])
    }
    return NSFont.systemFont(ofSize: size, weight: weight)
}

func drawText(
    _ text: String,
    at point: CGPoint,
    size: CGFloat,
    color: NSColor = NSColor(calibratedWhite: 0.1, alpha: 1.0),
    weight: NSFont.Weight = .regular,
    mono: Bool = false
) {
    let attrs: [NSAttributedString.Key: Any] = [
        .font: font(size, weight: weight, mono: mono),
        .foregroundColor: color
    ]
    let attributed = NSAttributedString(string: text, attributes: attrs)
    attributed.draw(at: point)
}

func roundedRect(_ rect: CGRect, radius: CGFloat, fill: NSColor) {
    fill.setFill()
    let path = NSBezierPath(roundedRect: rect, xRadius: radius, yRadius: radius)
    path.fill()
}

guard CommandLine.arguments.count >= 3 else {
    fputs("usage: render_group_portfolio_card.swift <input.json> <output.png>\n", stderr)
    exit(1)
}

let inputPath = CommandLine.arguments[1]
let outputPath = CommandLine.arguments[2]
let data = try Data(contentsOf: URL(fileURLWithPath: inputPath))
let snapshot = try JSONDecoder().decode(Snapshot.self, from: data)

let width: CGFloat = 1820
let margin: CGFloat = 32
let gap: CGFloat = 18
let titleHeight: CGFloat = 120
let overviewHeight: CGFloat = 160
var strategyHeights: [CGFloat] = []
for item in snapshot.strategies {
    strategyHeights.append(182 + CGFloat(max(item.positions.count, 1)) * 34)
}
let totalHeight = titleHeight + overviewHeight + margin * 2 + gap + strategyHeights.reduce(0, +) + CGFloat(max(strategyHeights.count - 1, 0)) * gap + margin
let size = NSSize(width: width, height: totalHeight)

let image = NSImage(size: size)
image.lockFocus()
guard let ctx = NSGraphicsContext.current?.cgContext else {
    fputs("graphics context unavailable\n", stderr)
    exit(1)
}
ctx.setFillColor(NSColor(calibratedRed: 0.97, green: 0.98, blue: 0.99, alpha: 1.0).cgColor)
ctx.fill(CGRect(origin: .zero, size: size))

func y(_ top: CGFloat) -> CGFloat { size.height - top }

drawText("主策略持仓总览", at: CGPoint(x: margin, y: y(58)), size: 34, color: NSColor(calibratedWhite: 0.08, alpha: 1.0), weight: .bold)
drawText("交易日 \(snapshot.trade_date) · \(snapshot.phase_label) · 生成于 \(snapshot.generated_at)", at: CGPoint(x: margin, y: y(92)), size: 18, color: NSColor(calibratedWhite: 0.38, alpha: 1.0))
drawText("说明：此图只供群整理展示，不回灌任何 agent 黑箱输入。", at: CGPoint(x: margin, y: y(118)), size: 16, color: NSColor(calibratedWhite: 0.46, alpha: 1.0))

var cursor: CGFloat = margin + titleHeight
roundedRect(CGRect(x: margin, y: size.height - cursor - overviewHeight, width: width - margin * 2, height: overviewHeight), radius: 24, fill: .white)
drawText("阶段总览", at: CGPoint(x: margin + 28, y: y(cursor + 40)), size: 24, color: NSColor(calibratedWhite: 0.08, alpha: 1.0), weight: .bold)
drawText("策略数 \(snapshot.book.strategy_count) | 总本金 \(money(snapshot.book.principal_total))", at: CGPoint(x: margin + 28, y: y(cursor + 76)), size: 18, color: NSColor(calibratedWhite: 0.28, alpha: 1.0))
let overviewItems: [(String, String, NSColor)] = [
    ("总资产", money(snapshot.book.equity), NSColor(calibratedWhite: 0.08, alpha: 1.0)),
    ("总盈亏", signedMoney(snapshot.book.total_pnl), valueColor(snapshot.book.total_pnl)),
    ("相对本金", percent(snapshot.book.principal_return_pct), valueColor(snapshot.book.principal_return_pct)),
    ("当日盈亏", signedMoney(snapshot.book.daily_pnl), valueColor(snapshot.book.daily_pnl))
]
for (index, item) in overviewItems.enumerated() {
    let x = margin + 28 + CGFloat(index) * 405
    drawText(item.0, at: CGPoint(x: x, y: y(cursor + 114)), size: 16, color: NSColor(calibratedWhite: 0.45, alpha: 1.0))
    drawText(item.1, at: CGPoint(x: x, y: y(cursor + 146)), size: 28, color: item.2, weight: .bold, mono: true)
}
cursor += overviewHeight + gap

for strategy in snapshot.strategies {
    let cardHeight = 182 + CGFloat(max(strategy.positions.count, 1)) * 34
    roundedRect(CGRect(x: margin, y: size.height - cursor - cardHeight, width: width - margin * 2, height: cardHeight), radius: 22, fill: .white)
    drawText(strategy.codename, at: CGPoint(x: margin + 24, y: y(cursor + 38)), size: 28, color: NSColor(calibratedWhite: 0.08, alpha: 1.0), weight: .bold)
    drawText("\(strategy.strategy_name) · \(strategy.agent_id)", at: CGPoint(x: margin + 24, y: y(cursor + 66)), size: 16, color: NSColor(calibratedWhite: 0.35, alpha: 1.0))

    let topMetrics: [(String, String, NSColor)] = [
        ("持仓市值", money(strategy.market_value), NSColor(calibratedWhite: 0.08, alpha: 1.0)),
        ("可用资金", money(strategy.cash), NSColor(calibratedWhite: 0.08, alpha: 1.0)),
        ("总盈亏", signedMoney(strategy.total_pnl), valueColor(strategy.total_pnl)),
        ("盈利率", percent(strategy.principal_return_pct), valueColor(strategy.principal_return_pct)),
        ("当日盈亏", signedMoney(strategy.daily_pnl), valueColor(strategy.daily_pnl)),
    ]
    for (index, item) in topMetrics.enumerated() {
        let x = margin + 24 + CGFloat(index) * 345
        drawText(item.0, at: CGPoint(x: x, y: y(cursor + 104)), size: 15, color: NSColor(calibratedWhite: 0.45, alpha: 1.0))
        drawText(item.1, at: CGPoint(x: x, y: y(cursor + 132)), size: 24, color: item.2, weight: .bold, mono: true)
    }
    if !strategy.daily_pnl_note.isEmpty {
        drawText(strategy.daily_pnl_note, at: CGPoint(x: margin + 24, y: y(cursor + 158)), size: 14, color: NSColor(calibratedWhite: 0.45, alpha: 1.0))
    }

    let headerY = cursor + 190
    ctx.setStrokeColor(NSColor(calibratedWhite: 0.92, alpha: 1.0).cgColor)
    ctx.setLineWidth(1)
    ctx.move(to: CGPoint(x: margin + 24, y: y(headerY - 14)))
    ctx.addLine(to: CGPoint(x: width - margin - 24, y: y(headerY - 14)))
    ctx.strokePath()

    drawText("代码 / 名称", at: CGPoint(x: margin + 24, y: y(headerY)), size: 14, color: NSColor(calibratedWhite: 0.40, alpha: 1.0), weight: .bold)
    drawText("持仓 / 可卖", at: CGPoint(x: margin + 420, y: y(headerY)), size: 14, color: NSColor(calibratedWhite: 0.40, alpha: 1.0), weight: .bold)
    drawText("成本 / 现价", at: CGPoint(x: margin + 660, y: y(headerY)), size: 14, color: NSColor(calibratedWhite: 0.40, alpha: 1.0), weight: .bold)
    drawText("浮盈亏", at: CGPoint(x: margin + 930, y: y(headerY)), size: 14, color: NSColor(calibratedWhite: 0.40, alpha: 1.0), weight: .bold)
    drawText("浮盈亏比例", at: CGPoint(x: margin + 1180, y: y(headerY)), size: 14, color: NSColor(calibratedWhite: 0.40, alpha: 1.0), weight: .bold)
    drawText("T+1", at: CGPoint(x: margin + 1435, y: y(headerY)), size: 14, color: NSColor(calibratedWhite: 0.40, alpha: 1.0), weight: .bold)

    if strategy.positions.isEmpty {
        drawText("当前空仓", at: CGPoint(x: margin + 24, y: y(headerY + 34)), size: 16, color: NSColor(calibratedWhite: 0.60, alpha: 1.0))
    } else {
        for (idx, row) in strategy.positions.enumerated() {
            let rowY = headerY + CGFloat(idx + 1) * 32
            let t1 = row.t1_blocked_quantity > 0 ? "冻结 \(row.t1_blocked_quantity) 股" : "可卖"
            drawText(trim(row.symbol, limit: 16), at: CGPoint(x: margin + 24, y: y(rowY)), size: 15, color: NSColor(calibratedWhite: 0.08, alpha: 1.0), mono: true)
            drawText(trim(row.name, limit: 12), at: CGPoint(x: margin + 160, y: y(rowY)), size: 15, color: NSColor(calibratedWhite: 0.25, alpha: 1.0))
            drawText("\(row.quantity) / \(row.sellable_quantity)", at: CGPoint(x: margin + 420, y: y(rowY)), size: 15, color: NSColor(calibratedWhite: 0.08, alpha: 1.0), mono: true)
            drawText("\(money(row.avg_cost)) / \(money(row.latest_price))", at: CGPoint(x: margin + 660, y: y(rowY)), size: 15, color: NSColor(calibratedWhite: 0.08, alpha: 1.0), mono: true)
            drawText(signedMoney(row.unrealized_pnl), at: CGPoint(x: margin + 930, y: y(rowY)), size: 15, color: valueColor(row.unrealized_pnl), mono: true)
            drawText(percent(row.unrealized_return_pct), at: CGPoint(x: margin + 1180, y: y(rowY)), size: 15, color: valueColor(row.unrealized_pnl), mono: true)
            drawText(t1, at: CGPoint(x: margin + 1435, y: y(rowY)), size: 15, color: NSColor(calibratedWhite: 0.25, alpha: 1.0))
        }
    }

    cursor += cardHeight + gap
}

image.unlockFocus()

guard let tiffData = image.tiffRepresentation,
      let bitmap = NSBitmapImageRep(data: tiffData),
      let pngData = bitmap.representation(using: .png, properties: [:]) else {
    fputs("failed to encode png\n", stderr)
    exit(1)
}

try pngData.write(to: URL(fileURLWithPath: outputPath))
