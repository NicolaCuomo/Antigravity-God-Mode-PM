package io.godmode.director;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.speech.tts.TextToSpeech;
import android.view.Window;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.util.Locale;

public class MainActivity extends Activity implements TextToSpeech.OnInitListener {
    private static final String BASE_URL = "http://127.0.0.1:4517/?client=android";
    private static final int ORIENTATION_AUTO = 0;
    private static final int ORIENTATION_PORTRAIT = 1;
    private static final int ORIENTATION_LANDSCAPE = 2;

    private WebView webView;
    private TextToSpeech tts;
    private boolean ttsReady = false;
    private Vibrator vibrator;
    private int orientationMode = ORIENTATION_AUTO;
    private String pendingPin = "";

    @SuppressLint({"SetJavaScriptEnabled", "AddJavascriptInterface"})
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        Window window = getWindow();
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        window.setStatusBarColor(Color.parseColor("#0B111E"));
        window.setNavigationBarColor(Color.parseColor("#0B111E"));

        vibrator = (Vibrator) getSystemService(VIBRATOR_SERVICE);
        tts = new TextToSpeech(this, this);

        webView = new WebView(this);
        webView.setBackgroundColor(Color.parseColor("#0B111E"));

        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);

        webView.addJavascriptInterface(new AndroidDirectorBridge(), "AndroidDirector");
        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request != null ? request.getUrl() : null;
                return !isAllowedUri(uri);
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request != null && request.isForMainFrame()) {
                    showReconnectPage();
                }
            }
        });

        setContentView(webView);
        pendingPin = extractPairPin(getIntent());
        loadTargetUrl(pendingPin);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        String nextPin = extractPairPin(intent);
        if (!nextPin.isEmpty()) {
            pendingPin = nextPin;
        }
        loadTargetUrl(pendingPin);
    }

    @Override
    public void onInit(int status) {
        ttsReady = (status == TextToSpeech.SUCCESS);
        if (ttsReady && tts != null) {
            tts.setLanguage(Locale.ITALIAN);
        }
    }

    @Override
    protected void onDestroy() {
        if (tts != null) {
            tts.stop();
            tts.shutdown();
        }
        super.onDestroy();
    }

    private String extractPairPin(Intent intent) {
        if (intent == null) {
            return "";
        }
        String raw = intent.getStringExtra("pair_pin");
        return raw != null ? raw.trim() : "";
    }

    private String buildTargetUrl(String pin) {
        if (pin != null && !pin.isEmpty()) {
            return BASE_URL + "&pair_pin=" + Uri.encode(pin);
        }
        return BASE_URL;
    }

    private void loadTargetUrl(String pin) {
        if (webView != null) {
            webView.loadUrl(buildTargetUrl(pin));
        }
    }

    private boolean isAllowedUri(Uri uri) {
        if (uri == null) {
            return false;
        }
        String scheme = uri.getScheme();
        String host = uri.getHost();
        int port = uri.getPort();
        if ("about".equalsIgnoreCase(scheme)) {
            return true;
        }
        if (!"http".equalsIgnoreCase(scheme)) {
            return false;
        }
        boolean validHost = "127.0.0.1".equals(host) || "localhost".equalsIgnoreCase(host);
        return validHost && port == 4517;
    }

    private void showReconnectPage() {
        final String retryUrl = buildTargetUrl(pendingPin);
        final String html = "<!DOCTYPE html><html><head><meta charset='UTF-8'/>"
            + "<meta name='viewport' content='width=device-width,initial-scale=1.0'/>"
            + "<style>"
            + "body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;"
            + "background:#0B111E;color:#F8FAFC;font-family:sans-serif;padding:20px;box-sizing:border-box;"
            + "background-image:radial-gradient(circle at 20% 15%,rgba(9,132,227,0.22),transparent 45%),"
            + "radial-gradient(circle at 80% 80%,rgba(99,102,241,0.16),transparent 45%);}"
            + ".box{max-width:340px;width:100%;background:#162032;border:1px solid rgba(255,255,255,0.12);"
            + "border-radius:16px;padding:22px;text-align:center;}"
            + "h2{margin:0 0 8px;font-size:18px;color:#38BDF8;}"
            + "p{margin:0 0 18px;font-size:13px;line-height:1.5;color:#CBD5E1;}"
            + "button{width:100%;min-height:46px;border-radius:10px;border:1px solid #0984E3;"
            + "background:rgba(9,132,227,0.28);color:#F8FAFC;font-size:14px;font-weight:700;}"
            + "</style></head><body><div class='box'>"
            + "<h2>Connessione al Mac in attesa</h2>"
            + "<p>Verifica il cavo USB, adb reverse sulla porta 4517 e tablet-serve attivo sul computer. Nuovo tentativo tra 3 secondi.</p>"
            + "<button type='button' onclick=\"window.location.href='" + retryUrl + "'\">Riprova ora</button>"
            + "</div><script>setTimeout(function(){window.location.href='" + retryUrl + "';},3000);</script>"
            + "</body></html>";
        webView.loadDataWithBaseURL("http://127.0.0.1:4517/", html, "text/html", "UTF-8", null);
    }

    private String orientationLabel(int mode) {
        if (mode == ORIENTATION_PORTRAIT) {
            return "Verticale";
        }
        if (mode == ORIENTATION_LANDSCAPE) {
            return "Orizzontale";
        }
        return "Auto";
    }

    private class AndroidDirectorBridge {
        @JavascriptInterface
        public void speak(String text, String lang) {
            if (!ttsReady || tts == null || text == null || text.trim().isEmpty()) {
                return;
            }
            Locale loc = (lang != null && lang.toLowerCase(Locale.US).startsWith("en"))
                ? Locale.US
                : Locale.ITALIAN;
            tts.setLanguage(loc);
            tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "gm_director");
        }

        @JavascriptInterface
        public void stopSpeak() {
            if (tts != null) {
                tts.stop();
            }
        }

        @JavascriptInterface
        public void vibrate(long ms) {
            if (vibrator == null || !vibrator.hasVibrator()) {
                return;
            }
            long clamped = Math.max(10L, Math.min(250L, ms));
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                vibrator.vibrate(VibrationEffect.createOneShot(clamped, VibrationEffect.DEFAULT_AMPLITUDE));
            } else {
                vibrator.vibrate(clamped);
            }
        }

        @JavascriptInterface
        public String toggleOrientation() {
            orientationMode = (orientationMode + 1) % 3;
            final int requested;
            if (orientationMode == ORIENTATION_PORTRAIT) {
                requested = ActivityInfo.SCREEN_ORIENTATION_PORTRAIT;
            } else if (orientationMode == ORIENTATION_LANDSCAPE) {
                requested = ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE;
            } else {
                requested = ActivityInfo.SCREEN_ORIENTATION_SENSOR;
            }
            runOnUiThread(() -> setRequestedOrientation(requested));
            return orientationLabel(orientationMode);
        }

        @JavascriptInterface
        public String getOrientationMode() {
            return orientationLabel(orientationMode);
        }
    }
}
