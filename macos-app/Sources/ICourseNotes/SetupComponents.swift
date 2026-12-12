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

// Guanghua's paired towers, central colonnade and lawn, drawn on the reader's paper.
struct CampusBanner: View {
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        Canvas { context, size in
            context.scaleBy(x: size.width / 540, y: size.height / 170)
            let ink = Color(red: 0.23, green: 0.31, blue: 0.34)
            let stone = Color(red: 0.83, green: 0.74, blue: 0.64)
            let light = Color(red: 0.99, green: 0.94, blue: 0.84)
            let lake = Color(red: 0.36, green: 0.52, blue: 0.57)
            let sage = Color(red: 0.38, green: 0.54, blue: 0.45)
            func box(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat, _ color: Color) {
                context.fill(Path(CGRect(x:x,y:y,width:w,height:h)), with: .color(color))
            }
            func oval(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat, _ color: Color) {
                context.fill(Path(ellipseIn:CGRect(x:x,y:y,width:w,height:h)), with:.color(color))
            }
            let sky = Gradient(colors:[lake.opacity(0.12), stone.opacity(0.10), light.opacity(0.32)])
            context.fill(Path(CGRect(x:0,y:0,width:540,height:170)), with:.linearGradient(sky, startPoint:.zero, endPoint:CGPoint(x:0,y:154)))
            oval(351, 23, 85, 85, Color(red:0.9,green:0.59,blue:0.34).opacity(0.37))
            for i in 0..<3 {
                let x = CGFloat(99 + 20*i), y = CGFloat(54 - i%2*12)
                var p = Path()
                p.move(to: CGPoint(x:x-6,y:y-3))
                p.addQuadCurve(to: CGPoint(x:x,y:y), control: CGPoint(x:x-2,y:y-3))
                p.addQuadCurve(to: CGPoint(x:x+6,y:y-3), control: CGPoint(x:x+2,y:y-3))
                context.stroke(p, with: .color(scheme == .dark ? light : ink.opacity(0.72)), lineWidth: 1)
            }
            for i in 0..<31 {
                let y = CGFloat(111-(i*17)%32)
                box(CGFloat(18*i),y,16,145-y,lake.opacity(0.09))
            }
            // Recessed central façade and the bridge between the towers.
            box(225,77,90,60,lake.opacity(0.62))
            for j in 0..<13 { box(228+CGFloat(j*7),78,1,56,light.opacity(0.75)) }
            for j in 0..<7 { box(225,83+CGFloat(j*7),90,0.7,ink.opacity(0.5)) }
            box(222,66,96,16,stone)
            box(222,65,96,2,light)
            box(222,68,96,9,ink.opacity(0.63))
            for j in 0..<11 { box(224+CGFloat(j*9),68,2.4,9,light) }
            box(222,80,96,1.5,ink.opacity(0.5))
            for side in [false, true] {
                let x: CGFloat = side ? 306 : 176
                box(x+5,12,48,5,stone)
                box(x,16,58,121,stone)
                box(x-2,15,62,2.4,light)
                box(x,18,58,1.1,ink.opacity(0.52))
                box(side ? x : x+47,19,11,111,ink.opacity(0.21))
                let face = side ? x+11 : x
                box(face,20,47,100,light.opacity(0.55))
                for j in 0..<7 {
                    let col = face+3+CGFloat(j)*6.1
                    box(col,22,4,95,lake.opacity(0.74))
                    box(col,22,0.8,95,ink.opacity(0.28))
                }
                for j in 0..<21 {
                    box(face,25+CGFloat(j)*4.3,47,1.25,light.opacity(0.9))
                    box(side ? x+2 : x+49,25+CGFloat(j)*4.3,7,1.3,ink.opacity(0.33))
                }
                for y in [CGFloat(32),67,101] { box(face,y,47,2.7,stone) }
                let wing: CGFloat = side ? 333 : 101
                box(wing,106,106,37,stone)
                box(wing-2,104,110,3,light)
                box(wing,107,106,1,ink.opacity(0.64))
                for j in 0..<14 {
                    let col = wing+4+CGFloat(j*7)
                    box(col,111,5,27,lake.opacity(0.77))
                    box(col-1,109,1.5,31,light)
                }
                for j in 0..<4 { box(wing,115+CGFloat(j*6),106,1.6,stone) }
            }
            box(178,114,184,29,stone)
            box(177,112,186,3,light)
            box(183,118,174,23,ink.opacity(0.71))
            for j in 0..<18 { box(183+CGFloat(j*10),118,4,24,light) }
            box(220,109,100,4,stone)
            box(217,108,106,2,light)
            for j in 0..<8 { box(225+CGFloat(j*12),114,5,28,light) }
            for j in 0..<4 { box(217-CGFloat(j*3),142+CGFloat(j*2),106+CGFloat(j*6),1.5,stone) }
            for i in 0..<38 {
                let x = CGFloat(i < 19 ? i*10 : 360+(i-19)*10)
                let h = CGFloat(19+(i*29)%27)
                let y = 144-h
                oval(x-15,y,31,h,sage.opacity(0.37))
                oval(x-9,y+7,22,h-4,sage.opacity(0.46))
                box(x, y+12, 1, h-9, ink.opacity(0.45))
            }
            box(0,146,540,2,sage.opacity(0.5))
            box(0,150,540,20,sage.opacity(0.17))
            for i in 0..<3 { box(CGFloat(40+i*58),154+CGFloat(i*5),CGFloat(120+i*43),0.8,sage.opacity(0.3)) }
        }.frame(height: 167).clipShape(RoundedRectangle(cornerRadius: 13))
            .brightness(scheme == .dark ? -0.18 : 0).accessibilityLabel("复旦大学光华楼")
    }
}
