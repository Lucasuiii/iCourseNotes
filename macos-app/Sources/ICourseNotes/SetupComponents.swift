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

// A small campus skyline, drawn at the window's current display scale.
struct CampusBanner: View {
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        Canvas { context, size in
            context.scaleBy(x: size.width / 530, y: size.height / 180)
            func rect(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat, _ color: Color) {
                context.fill(Path(CGRect(x: x, y: y, width: w, height: h)), with: .color(color))
            }
            func circle(_ x: CGFloat, _ y: CGFloat, _ r: CGFloat, _ color: Color) {
                context.fill(Path(ellipseIn: CGRect(x: x-r, y: y-r, width: 2*r, height: 2*r)), with: .color(color))
            }
            let ivory = Color(red: 1, green: 0.93, blue: 0.79)
            let clay = Color(red: 0.76, green: 0.34, blue: 0.20)
            let pine = Color(red: 0.12, green: 0.31, blue: 0.30)
            rect(0, 0, 530, 180, ivory)
            circle(400, 75, 51, .orange.opacity(0.65))
            for i in 0..<20 {
                let x = CGFloat(i * 29)
                let h = CGFloat((i*31)%42)
                rect(x, 90+h, 26, 85, clay.opacity(0.13))
                circle(x, 149, CGFloat(22+(i*7)%17), pine.opacity(0.4))
            }
            for i in 0..<3 {
                let x = CGFloat(151 + 83*i)
                let y: CGFloat = i == 1 ? 29 : 58
                rect(x, y, 62, 135, clay)
                rect(x+44, y, 18, 135, .black.opacity(0.17))
                rect(x-4, y, 70, 5, pine)
                for j in 0..<6 {
                    rect(x+5, y+10+CGFloat(j*11), 34, 5, ivory.opacity(0.86))
                    rect(x+48, y+10+CGFloat(j*11), 10, 5, ivory.opacity(0.44))
                }
            }
            rect(112, 117, 307, 48, clay)
            rect(109, 113, 313, 6, pine)
            for i in 0..<11 {
                let x = CGFloat(135+i*26)
                circle(x, 139, 9, ivory)
                rect(x-9, 139, 18, 25, ivory)
            }
            for i in 0..<12 {
                let x = CGFloat(i < 6 ? i*21 : 425+(i-6)*21)
                circle(x, 154, CGFloat(21+(i*11)%20), pine)
            }
            rect(0, 163, 530, 17, pine)
            for i in 0..<3 {
                let x = CGFloat(62+i*26), y = CGFloat(54-(i%2)*15)
                var bird = Path()
                bird.move(to: CGPoint(x:x-9,y:y-4))
                bird.addQuadCurve(to: CGPoint(x:x,y:y), control: CGPoint(x:x-2,y:y-5))
                bird.addQuadCurve(to: CGPoint(x:x+9,y:y-4), control: CGPoint(x:x+2,y:y-5))
                context.stroke(bird, with: .color(pine), lineWidth: 1.6)
            }
        }.frame(height: 170).clipShape(RoundedRectangle(cornerRadius: 17))
            .brightness(scheme == .dark ? -0.18 : 0).accessibilityHidden(true)
    }
}
