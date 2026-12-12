import SwiftUI

struct PrivateEntry: View {
    let title: String
    @Binding var text: String
    @State private var visible = false
    @Environment(\.controlActiveState) private var activity

    var body: some View {
        HStack(spacing: 8) {
            Group {
                if visible { TextField(title, text: $text) }
                else { SecureField(title, text: $text) }
            }.textFieldStyle(.plain)
            Button { visible.toggle() } label: {
                Image(systemName: visible ? "eye.slash" : "eye").frame(width: 20)
            }.buttonStyle(.plain).foregroundStyle(.secondary)
                .accessibilityLabel(visible ? "隐藏内容" : "显示内容")
        }
        .padding(.horizontal, 10).frame(height: 34)
        .background(.background, in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(AppTheme.cardBorder))
        .onChange(of: activity) { _, value in if value == .inactive { visible = false } }
        .onDisappear { visible = false }
    }
}

// A quiet architectural sketch on the same paper as the rest of the reader.
struct CampusBanner: View {
    @Environment(\.colorScheme) private var scheme
    var body: some View {
        Canvas { context, size in
            context.scaleBy(x: size.width / 540, y: size.height / 155)
            let ink = scheme == .dark ? Color.white.opacity(0.58) : Color(red: 0.38, green: 0.40, blue: 0.37)
            let sage = Color(red: 0.55, green: 0.63, blue: 0.56)
            func line(_ a: CGFloat, _ b: CGFloat, _ x: CGFloat, _ y: CGFloat, _ alpha: Double = 0.48) {
                var p = Path()
                p.move(to: CGPoint(x:a, y:b))
                p.addLine(to: CGPoint(x:x, y:y))
                context.stroke(p, with: .color(ink.opacity(alpha)), lineWidth: 0.8)
            }
            func box(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat, _ opacity: Double) {
                let p = Path(CGRect(x: x, y: y, width: w, height: h))
                context.fill(p, with: .color(sage.opacity(opacity)))
                context.stroke(p, with: .color(ink.opacity(0.54)), lineWidth: 0.75)
            }
            context.fill(Path(ellipseIn: CGRect(x: 335, y: 19, width: 73, height: 73)),
                         with: .color(Color(red: 0.84, green: 0.64, blue: 0.46).opacity(0.16)))
            for i in 0..<3 {
                let x = CGFloat(101 + 19*i), y = CGFloat(57 - i%2*12)
                var p = Path()
                p.move(to: CGPoint(x:x-6,y:y-3))
                p.addQuadCurve(to: CGPoint(x:x,y:y), control: CGPoint(x:x-2,y:y-3))
                p.addQuadCurve(to: CGPoint(x:x+6,y:y-3), control: CGPoint(x:x+2,y:y-3))
                context.stroke(p, with: .color(ink.opacity(0.6)), lineWidth: 0.9)
            }
            for (x, y) in [(CGFloat(168), CGFloat(54)), (248, 19), (328, 54)] {
                box(x, y, 44, 105-y, 0.04)
                box(x+34, y, 10, 105-y, 0.13)
                box(x-2, y-2, 48, 3, 0.12)
                for row in stride(from: y+6, through: 101, by: 6) {
                    line(x+3, row, x+31, row, 0.37)
                    line(x+3, row+2, x+31, row+2, 0.23)
                    line(x+36, row, x+42, row, 0.32)
                }
                for j in 0..<4 { let t = x+CGFloat(5+j*8); line(t,y+6,t,101,0.28) }
            }
            for x in [CGFloat(212), 292] {
                for y in [CGFloat(78), 92] { box(x, y, 36, 4, 0.12) }
            }
            box(134, 105, 272, 31, 0.045)
            box(130, 102, 280, 4, 0.12)
            for i in 0..<13 {
                let x = CGFloat(143+i*20)
                var arch = Path()
                arch.move(to: CGPoint(x:x,y:136))
                arch.addLine(to: CGPoint(x:x,y:119))
                arch.addCurve(to: CGPoint(x:x+14,y:119), control1: CGPoint(x:x,y:109), control2: CGPoint(x:x+14,y:109))
                arch.addLine(to: CGPoint(x:x+14,y:136))
                context.stroke(arch, with: .color(ink.opacity(0.62)), lineWidth: 0.8)
            }
            for i in 0..<12 {
                let x = CGFloat(i < 6 ? 23+i*21 : 412+(i-6)*21)
                let h = CGFloat(23+(i*17)%33)
                let p = Path(ellipseIn: CGRect(x:x-15,y:130-h,width:30,height:h))
                context.fill(p, with: .color(sage.opacity(0.10)))
                context.stroke(p, with: .color(sage.opacity(0.42)), lineWidth: 0.75)
                line(x,136,x,130-h*0.70,0.44)
                line(x,125,x-7,116,0.33)
                line(x,120,x+6,114,0.33)
            }
            line(4,136,536,136)
            line(90,140,447,140,0.21)
        }.frame(height: 153).accessibilityHidden(true)
    }
}
