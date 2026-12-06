package com.digua.sparkbotrc.ui

import android.animation.ValueAnimator
import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Color
import android.view.MotionEvent
import android.view.View
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.digua.sparkbotrc.server.TankProtocol
import kotlinx.coroutines.delay
import org.json.JSONObject

@Composable
internal fun rememberDiguaExpression(
    carId: String,
    snapshot: TankProtocol.ArenaCarSnapshot?,
    matchState: String,
    online: Boolean,
    selected: Boolean = false,
    reaction: String? = null
): String {
    val score = snapshot?.score?.takeIf { online && matchState == "running" }
    var lastScore by remember(carId) { mutableStateOf(score) }
    var celebrating by remember(carId) { mutableStateOf(false) }
    LaunchedEffect(carId, score) {
        val previous = lastScore
        lastScore = score
        celebrating = previous != null && score != null && score > previous
        if (celebrating) {
            delay(2200)
            celebrating = false
        }
    }

    return when {
        !online -> "sleepy"
        snapshot?.penaltyState == "PENALTY" -> "shocked"
        snapshot?.penaltyState in setOf("RECOVERY", "IMMUNE") -> "embarrassed"
        snapshot?.penaltyState == "ELIMINATED" -> "sad"
        reaction != null -> reaction
        matchState == "preparing" -> "surprised"
        matchState == "paused" -> "sleepy"
        matchState == "finished" -> "happy"
        celebrating -> "laughing"
        selected -> "loving"
        matchState == "running" -> if (snapshot?.role == "player") "cool" else "thinking"
        else -> "neutral"
    }
}

@Composable
internal fun DiguaFace(expression: String, modifier: Modifier = Modifier) {
    val assets = LocalContext.current.assets
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    val faceHtml = remember(assets) {
        assets.open("digua_face.html").bufferedReader().use { it.readText() }
    }

    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(11.dp),
        color = CockpitColors.Background,
        border = BorderStroke(1.dp, CockpitColors.Border)
    ) {
        AndroidView(
            modifier = Modifier.fillMaxSize().padding(3.dp),
            factory = { context -> DiguaFaceView(context, faceHtml, lifecycle, expression) },
            update = { it.setExpression(expression) },
            onRelease = { it.release() }
        )
    }
}

private class DiguaFaceView(
    context: Context,
    html: String,
    private val lifecycle: Lifecycle,
    initialExpression: String
) : WebView(context), DefaultLifecycleObserver {
    private var expression = initialExpression
    private var loaded = false
    private var playing = false

    init {
        configureView()
        loadDataWithBaseURL("https://digua-face.invalid/", html, "text/html", "UTF-8", null)
        lifecycle.addObserver(this)
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun configureView() {
        settings.javaScriptEnabled = true
        settings.blockNetworkLoads = true
        settings.allowFileAccess = false
        settings.allowContentAccess = false
        setBackgroundColor(Color.TRANSPARENT)
        isVerticalScrollBarEnabled = false
        isHorizontalScrollBarEnabled = false
        isFocusable = false
        importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = true

            override fun onPageFinished(view: WebView, url: String) {
                loaded = true
                updatePage(snap = true)
            }
        }
    }

    override fun dispatchTouchEvent(event: MotionEvent) = false

    fun setExpression(next: String) {
        if (next == expression) return
        expression = next
        updatePage()
    }

    override fun onStart(owner: LifecycleOwner) {
        onResume()
        playing = true
        updatePage()
    }

    override fun onStop(owner: LifecycleOwner) {
        playing = false
        updatePage()
        onPause()
    }

    fun release() {
        lifecycle.removeObserver(this)
        stopLoading()
        destroy()
    }

    private fun updatePage(snap: Boolean = false) {
        if (!loaded) return
        val reduceMotion = !ValueAnimator.areAnimatorsEnabled()
        evaluateJavascript("window.setDiguaFace(${JSONObject.quote(expression)},$playing,$reduceMotion,$snap)", null)
    }
}
