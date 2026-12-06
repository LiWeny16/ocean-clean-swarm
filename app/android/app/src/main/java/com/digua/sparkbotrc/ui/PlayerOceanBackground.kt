package com.digua.sparkbotrc.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.TransformOrigin
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.unit.dp
import com.digua.sparkbotrc.R

internal object OceanUi {
    val Ink = Color(0xFF074767)
    val Blue = Color(0xFF198DC4)
    val DeepBlue = Color(0xFF167EAF)
    val Mint = Color(0xFF93F3D3)
    val Foam = Color(0xFFDEF8FC)
    val Shallow = Color(0xFFA8E4F2)
}

/** Painted scenery is packaged offline; text and controls remain native Compose elements. */
@Composable
internal fun OceanBackground() {
    BoxWithConstraints(Modifier.fillMaxSize()) {
        // On tall tablets, lift the painted horizon to meet the HUD scenery instead of
        // leaving the boat floating in sky. Uniform zoom preserves the artwork's proportions.
        val zoom = (1f + (maxHeight / 400.dp - 1f) * .2f).coerceIn(1f, 1.25f)
        Image(painterResource(R.drawable.ocean_backdrop_v1), contentDescription = null,
            modifier = Modifier.matchParentSize().graphicsLayer {
                scaleX = zoom
                scaleY = zoom
                transformOrigin = TransformOrigin(.5f, 1f)
            }, contentScale = ContentScale.Crop)
    }
}

/** Anchor sprites to the HUD, so taller tablets do not hide them behind the control cards. */
@Composable
internal fun PlayerHudScenery(modifier: Modifier = Modifier) {
    BoxWithConstraints(modifier) {
        // Keep the center 46% clear for score, counters and game-state messages.
        val sceneryWidth = (maxWidth * .27f).coerceAtMost(260.dp)
        Image(painterResource(R.drawable.recycling_boat_v1), contentDescription = null,
            modifier = Modifier.align(Alignment.BottomStart).width(sceneryWidth).fillMaxHeight(),
            alignment = Alignment.BottomStart, contentScale = ContentScale.Fit)
        Image(painterResource(R.drawable.lighthouse_island_v1), contentDescription = null,
            modifier = Modifier.align(Alignment.BottomEnd).width(sceneryWidth).fillMaxHeight(),
            alignment = Alignment.BottomEnd, contentScale = ContentScale.Fit)
    }
}

/** Purely decorative layer: no pointer handlers or accessibility nodes above the controls. */
@Composable
internal fun ControlWellScenery(modifier: Modifier = Modifier, mirror: Boolean) {
    Box(modifier.background(Brush.verticalGradient(listOf(Color(0xFFB6ECF6), OceanUi.Shallow)))) {
        Image(painterResource(R.drawable.ocean_backdrop_v1), contentDescription = null,
            modifier = Modifier.matchParentSize().alpha(.12f), contentScale = ContentScale.Crop,
            alignment = Alignment.BottomCenter)
        // The source has clear space at top/right; mirror only its placement for the right card.
        Image(painterResource(R.drawable.coral_corner_v1), contentDescription = null,
            modifier = Modifier.align(if (mirror) Alignment.BottomEnd else Alignment.BottomStart)
                .fillMaxHeight().aspectRatio(1f).graphicsLayer { scaleX = if (mirror) -1f else 1f },
            contentScale = ContentScale.Fit)
    }
}
