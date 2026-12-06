package com.digua.sparkbotrc.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.translate

internal object OceanUi {
    val Ink = Color(0xFF074767)
    val Blue = Color(0xFF198DC4)
    val DeepBlue = Color(0xFF167EAF)
    val Mint = Color(0xFF93F3D3)
    val Foam = Color(0xFFDEF8FC)
    val Shallow = Color(0xFFA8E4F2)
}

/** Lightweight, resolution-independent scenery; no bitmap UI or external art is required. */
@Composable
internal fun OceanBackground() {
    Canvas(Modifier.fillMaxSize()) {
        val w = size.width
        val h = size.height
        drawRect(Brush.verticalGradient(listOf(Color(0xFF54C7EF), Color(0xFF29B7E0), Color(0xFF078EBF))))
        fun wave(y: Float, amplitude: Float, color: Color) {
            val p = Path().apply {
                moveTo(0f, y)
                cubicTo(w * .16f, y - amplitude, w * .30f, y + amplitude, w * .48f, y)
                cubicTo(w * .68f, y - amplitude, w * .80f, y + amplitude, w, y - amplitude * .2f)
                lineTo(w, h); lineTo(0f, h); close()
            }
            drawPath(p, color)
        }
        wave(h * .34f, h * .08f, Color.White.copy(alpha = .14f))
        wave(h * .39f, h * .07f, OceanUi.Blue.copy(alpha = .25f))
        wave(h * .88f, h * .08f, OceanUi.DeepBlue.copy(alpha = .25f))

        // Small friendly recycling boat, sitting beside the score panel.
        val u = minOf(w * .0011f, h * .0022f)
        translate(w * .13f, h * .30f) {
            val hull = Path().apply {
                moveTo(-62*u, 5*u); lineTo(64*u, 5*u)
                quadraticTo(53*u, 38*u, 30*u, 38*u)
                lineTo(-33*u, 38*u); quadraticTo(-57*u, 30*u, -62*u, 5*u); close()
            }
            drawRoundRect(Color(0xFFE8FBFF), Offset(-39*u, -35*u), Size(80*u, 51*u), CornerRadius(16*u))
            drawRoundRect(OceanUi.DeepBlue, Offset(-28*u, -26*u), Size(58*u, 34*u), CornerRadius(10*u))
            drawCircle(Color(0xFFFFDB7B), 8*u, Offset(0f, -40*u))
            drawPath(hull, Color(0xFF117EB9))
            drawLine(Color.White, Offset(-52*u, 10*u), Offset(53*u, 10*u), 6*u, StrokeCap.Round)
            for (x in listOf(-13f, 13f)) drawArc(OceanUi.Mint, 190f, 160f, false, Offset((x-4)*u,-14*u), Size(8*u,8*u), style=Stroke(3*u, cap=StrokeCap.Round))
            drawArc(OceanUi.Mint, 20f, 140f, false, Offset(-6*u,-10*u), Size(12*u,10*u), style=Stroke(2*u, cap=StrokeCap.Round))
            drawLine(Color.White.copy(alpha=.8f), Offset(-69*u,40*u), Offset(61*u,40*u), 3*u, StrokeCap.Round)
        }
        // Distant headland and lighthouse; intentionally quieter than the controls.
        translate(w * .90f, h * .32f) {
            drawOval(Color(0xFF83DDBE), Offset(-73*u, 8*u), Size(150*u,40*u))
            val tower = Path().apply { moveTo(-12*u,18*u); lineTo(-7*u,-38*u); lineTo(9*u,-38*u); lineTo(16*u,18*u); close() }
            drawPath(tower, Color(0xFFF3FDF8))
            drawRect(OceanUi.Blue, Offset(-8*u,-26*u), Size(18*u,10*u))
            drawRoundRect(OceanUi.Blue, Offset(-12*u,-43*u), Size(26*u,7*u), CornerRadius(3*u))
            drawCircle(Color(0xFFFFDE7F), 5*u, Offset(1*u,-47*u))
            drawRect(OceanUi.Blue, Offset(-2*u,1*u), Size(7*u,17*u))
        }
        for ((x,y) in listOf(.78f to .23f, .82f to .19f)) {
            val bird = Path().apply { moveTo(w*x-10*u,h*y); quadraticTo(w*x-3*u,h*y-7*u,w*x,h*y); quadraticTo(w*x+6*u,h*y-8*u,w*x+15*u,h*y-5*u) }
            drawPath(bird, Color.White.copy(alpha=.9f), style=Stroke(3*u, cap=StrokeCap.Round))
        }
    }
}
