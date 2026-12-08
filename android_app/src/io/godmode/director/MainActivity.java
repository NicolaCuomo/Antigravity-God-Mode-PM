package io.godmode.director;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ActivityInfo;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.speech.tts.TextToSpeech;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

public class MainActivity extends Activity implements TextToSpeech.OnInitListener {
    private static final String BASE_URL = "http://127.0.0.1:4517";
    private static final int CONNECT_TIMEOUT_MS = 5000;
    private static final int READ_TIMEOUT_MS = 12000;
    private static final long POLL_INTERVAL_MS = 4000L;
    private static final long RECONNECT_INTERVAL_MS = 3000L;
    private static final long ACTION_BANNER_DURATION_MS = 4500L;

    private static final int BANNER_GREEN = 1;
    private static final int BANNER_AMBER = 2;
    private static final int BANNER_RED = 3;

    private static final String PREFS_NAME = "gm_director_prefs";
    private static final String PREF_THEME = "theme";
    private static final String THEME_DARK = "dark";
    private static final String THEME_LIGHT = "light";

    private static final int ORIENTATION_LANDSCAPE = 0;
    private static final int ORIENTATION_PORTRAIT = 1;
    private static final int ORIENTATION_AUTO = 2;

    private static final int VIEW_DASHBOARD = 0;
    private static final int VIEW_PIN = 1;
    private static final int VIEW_RECONNECT = 2;

    private SharedPreferences prefs;
    private TextToSpeech tts;
    private boolean ttsReady = false;
    private Vibrator vibrator;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final ExecutorService networkExecutor = Executors.newSingleThreadExecutor();

    private String sessionCookie = "";
    private String csrfToken = "";
    private String pendingPin = "";
    private String pinBuffer = "";
    private String pinError = "";
    private boolean authSubmitting = false;

    private String theme = THEME_DARK;
    private boolean audioOn = true;
    private int orientationMode = ORIENTATION_LANDSCAPE;
    private int currentViewMode = VIEW_DASHBOARD;

    private JSONObject snapshotJson = null;
    private String lastSnapshotRaw = "";
    private String currentEntityId = "";
    private boolean userSelectedEntity = false;
    private String selectedCardId = "";
    private String voiceLabel = "Company Director";
    private String voiceText = "Caricamento stato live delle Regie in corso...";
    private boolean voiceInitialized = false;
    private boolean actionInFlight = false;
    private String errorMessage = "";
    private String actionBannerText = "";
    private int actionBannerTone = BANNER_GREEN;
    private Toast activeToast = null;
    private String lastConnectError = "";
    private String lastRenderSignature = "";
    private boolean isResumed = false;

    private FrameLayout rootLayout;
    private LinearLayout dashboardContainer;
    private LinearLayout topBarContainer;
    private FrameLayout dashboardBodyContainer;
    private ScrollView dashboardScroll;
    private LinearLayout dashboardContent;
    private LinearLayout landscapeColumnsRow;
    private ScrollView leftPaneScroll;
    private LinearLayout leftPaneContent;
    private ScrollView rightPaneScroll;
    private LinearLayout rightPaneContent;
    private ScrollView pinScroll;
    private ScrollView reconnectScroll;

    private final Runnable pollRunnable = new Runnable() {
        @Override
        public void run() {
            if (!isResumed || currentViewMode != VIEW_DASHBOARD) {
                return;
            }
            fetchDirectorSnapshot(false);
        }
    };

    private final Runnable reconnectRunnable = new Runnable() {
        @Override
        public void run() {
            if (!isResumed || currentViewMode != VIEW_RECONNECT) {
                return;
            }
            attemptConnectOrAuth();
        }
    };

    private final Runnable clearActionBannerRunnable = new Runnable() {
        @Override
        public void run() {
            if (!actionBannerText.isEmpty()) {
                actionBannerText = "";
                renderCurrentState(false);
            }
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        Window window = getWindow();
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        prefs = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE);
        String savedTheme = prefs.getString(PREF_THEME, THEME_DARK);
        theme = THEME_LIGHT.equals(savedTheme) ? THEME_LIGHT : THEME_DARK;

        vibrator = (Vibrator) getSystemService(VIBRATOR_SERVICE);
        tts = new TextToSpeech(this, this);

        buildRootViews();
        applySystemBarTheme();
        setContentView(rootLayout);

        pendingPin = extractPairPin(getIntent());
        renderCurrentState(true);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        String nextPin = extractPairPin(intent);
        if (!nextPin.isEmpty()) {
            pendingPin = nextPin;
            if (isResumed) {
                attemptConnectOrAuth();
            }
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        isResumed = true;
        attemptConnectOrAuth();
    }

    @Override
    protected void onPause() {
        isResumed = false;
        stopScheduledTimers();
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        isResumed = false;
        stopScheduledTimers();
        mainHandler.removeCallbacks(clearActionBannerRunnable);
        if (activeToast != null) {
            activeToast.cancel();
            activeToast = null;
        }
        networkExecutor.shutdownNow();
        if (tts != null) {
            tts.stop();
            tts.shutdown();
        }
        super.onDestroy();
    }

    @Override
    public void onConfigurationChanged(Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        renderCurrentState(true);
    }

    @Override
    public void onInit(int status) {
        ttsReady = (status == TextToSpeech.SUCCESS);
        if (ttsReady && tts != null) {
            tts.setLanguage(Locale.ITALIAN);
        }
    }

    private void buildRootViews() {
        rootLayout = new FrameLayout(this);
        rootLayout.setLayoutParams(new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));

        dashboardContainer = new LinearLayout(this);
        dashboardContainer.setOrientation(LinearLayout.VERTICAL);
        dashboardContainer.setLayoutParams(new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));

        topBarContainer = new LinearLayout(this);
        topBarContainer.setOrientation(LinearLayout.VERTICAL);
        topBarContainer.setPadding(dp(14), dp(10), dp(14), dp(0));
        dashboardContainer.addView(topBarContainer, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));

        dashboardBodyContainer = new FrameLayout(this);
        dashboardContainer.addView(dashboardBodyContainer, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                0,
                1f));

        dashboardScroll = new ScrollView(this);
        dashboardScroll.setFillViewport(true);
        dashboardContent = new LinearLayout(this);
        dashboardContent.setOrientation(LinearLayout.VERTICAL);
        dashboardContent.setPadding(dp(14), dp(8), dp(14), dp(22));
        dashboardScroll.addView(dashboardContent, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));
        dashboardBodyContainer.addView(dashboardScroll, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));

        landscapeColumnsRow = new LinearLayout(this);
        landscapeColumnsRow.setOrientation(LinearLayout.HORIZONTAL);
        landscapeColumnsRow.setPadding(dp(12), dp(8), dp(12), dp(8));

        leftPaneScroll = new ScrollView(this);
        leftPaneScroll.setFillViewport(true);
        leftPaneContent = new LinearLayout(this);
        leftPaneContent.setOrientation(LinearLayout.VERTICAL);
        leftPaneContent.setPadding(0, 0, 0, dp(12));
        leftPaneScroll.addView(leftPaneContent, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));
        LinearLayout.LayoutParams leftLp = new LinearLayout.LayoutParams(
                0,
                ViewGroup.LayoutParams.MATCH_PARENT,
                0.44f);
        leftLp.rightMargin = dp(10);
        landscapeColumnsRow.addView(leftPaneScroll, leftLp);

        rightPaneScroll = new ScrollView(this);
        rightPaneScroll.setFillViewport(true);
        rightPaneContent = new LinearLayout(this);
        rightPaneContent.setOrientation(LinearLayout.VERTICAL);
        rightPaneContent.setPadding(0, 0, 0, dp(12));
        rightPaneScroll.addView(rightPaneContent, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));
        LinearLayout.LayoutParams rightLp = new LinearLayout.LayoutParams(
                0,
                ViewGroup.LayoutParams.MATCH_PARENT,
                0.56f);
        landscapeColumnsRow.addView(rightPaneScroll, rightLp);

        dashboardBodyContainer.addView(landscapeColumnsRow, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));

        pinScroll = new ScrollView(this);
        pinScroll.setFillViewport(true);
        reconnectScroll = new ScrollView(this);
        reconnectScroll.setFillViewport(true);

        rootLayout.addView(dashboardContainer);
        rootLayout.addView(pinScroll);
        rootLayout.addView(reconnectScroll);
    }

    private void stopScheduledTimers() {
        mainHandler.removeCallbacks(pollRunnable);
        mainHandler.removeCallbacks(reconnectRunnable);
    }

    private void schedulePoll() {
        mainHandler.removeCallbacks(pollRunnable);
        if (isResumed && currentViewMode == VIEW_DASHBOARD) {
            mainHandler.postDelayed(pollRunnable, POLL_INTERVAL_MS);
        }
    }

    private void scheduleReconnect() {
        mainHandler.removeCallbacks(reconnectRunnable);
        if (isResumed && currentViewMode == VIEW_RECONNECT) {
            mainHandler.postDelayed(reconnectRunnable, RECONNECT_INTERVAL_MS);
        }
    }

    private void attemptConnectOrAuth() {
        stopScheduledTimers();
        if (!pendingPin.isEmpty()) {
            submitPin(pendingPin, true);
        } else if (sessionCookie.isEmpty()) {
            fetchDirectorSnapshot(false);
        } else {
            fetchDirectorSnapshot(false);
        }
    }

    private String extractPairPin(Intent intent) {
        if (intent == null) {
            return "";
        }
        String raw = intent.getStringExtra("pair_pin");
        return raw != null ? raw.trim() : "";
    }

    private boolean isLightTheme() {
        return THEME_LIGHT.equals(theme);
    }

    private int colorBg() {
        return Color.parseColor(isLightTheme() ? "#F8FAFC" : "#0B111E");
    }

    private int colorCard() {
        return Color.parseColor(isLightTheme() ? "#FFFFFF" : "#162032");
    }

    private int colorCardChild() {
        return Color.parseColor(isLightTheme() ? "#F1F5F9" : "#111A2C");
    }

    private int colorCardSelected() {
        return Color.parseColor(isLightTheme() ? "#EFF6FF" : "#1C2D4A");
    }

    private int colorBorder() {
        return Color.parseColor(isLightTheme() ? "#CBD5E1" : "#263B5E");
    }

    private int colorBorderActive() {
        return Color.parseColor("#38BDF8");
    }

    private int colorAccent() {
        return Color.parseColor("#0984E3");
    }

    private int colorGreen() {
        return Color.parseColor("#10B981");
    }

    private int colorAmber() {
        return Color.parseColor("#F59E0B");
    }

    private int colorRed() {
        return Color.parseColor("#EF4444");
    }

    private int colorText() {
        return Color.parseColor(isLightTheme() ? "#0B111E" : "#F8FAFC");
    }

    private int colorTextSoft() {
        return Color.parseColor(isLightTheme() ? "#1E293B" : "#CBD5E1");
    }

    private int colorMuted() {
        return Color.parseColor(isLightTheme() ? "#64748B" : "#94A3B8");
    }

    private int dp(int value) {
        return Math.round(TypedValue.applyDimension(
                TypedValue.COMPLEX_UNIT_DIP,
                value,
                getResources().getDisplayMetrics()));
    }

    private GradientDrawable roundedBox(int fillColor, int borderColor, int radiusDp, int strokeDp) {
        GradientDrawable d = new GradientDrawable();
        d.setShape(GradientDrawable.RECTANGLE);
        d.setColor(fillColor);
        d.setCornerRadius(dp(radiusDp));
        if (strokeDp > 0) {
            d.setStroke(dp(strokeDp), borderColor);
        }
        return d;
    }

    private GradientDrawable circleDot(int color) {
        GradientDrawable d = new GradientDrawable();
        d.setShape(GradientDrawable.OVAL);
        d.setColor(color);
        return d;
    }

    @SuppressWarnings("deprecation")
    private void applySystemBarTheme() {
        Window window = getWindow();
        int bg = colorBg();
        window.setStatusBarColor(bg);
        window.setNavigationBarColor(bg);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            View decor = window.getDecorView();
            int flags = decor.getSystemUiVisibility();
            if (isLightTheme()) {
                flags |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    flags |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                }
            } else {
                flags &= ~View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    flags &= ~View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                }
            }
            decor.setSystemUiVisibility(flags);
        }
        if (rootLayout != null) {
            rootLayout.setBackgroundColor(bg);
        }
    }

    private void vibrateMs(long ms) {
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

    private void speakText(String label, String text, boolean allowSpeech) {
        if (label != null && !label.trim().isEmpty()) {
            voiceLabel = label.trim();
        }
        if (text != null && !text.trim().isEmpty()) {
            voiceText = text.trim();
        }
        voiceInitialized = true;
        if (allowSpeech && audioOn && ttsReady && tts != null && text != null && !text.trim().isEmpty()) {
            tts.setLanguage(Locale.ITALIAN);
            tts.speak(text.trim(), TextToSpeech.QUEUE_FLUSH, null, "gm_director");
        }
    }

    private void stopSpeaking() {
        if (tts != null) {
            tts.stop();
        }
    }

    private void showActionBanner(String message, int tone, boolean showToast) {
        mainHandler.removeCallbacks(clearActionBannerRunnable);
        actionBannerText = message != null ? message.trim() : "";
        actionBannerTone = tone;
        if (!actionBannerText.isEmpty()) {
            mainHandler.postDelayed(clearActionBannerRunnable, ACTION_BANNER_DURATION_MS);
            if (showToast) {
                if (activeToast != null) {
                    activeToast.cancel();
                }
                activeToast = Toast.makeText(this, actionBannerText, Toast.LENGTH_SHORT);
                activeToast.show();
            }
        }
    }

    private String orientationButtonText() {
        if (orientationMode == ORIENTATION_PORTRAIT) {
            return "Ruota: Vert";
        }
        if (orientationMode == ORIENTATION_LANDSCAPE) {
            return "Ruota: Orizz";
        }
        return "Ruota: Auto";
    }

    private boolean isLandscapeOrientation() {
        return getResources().getConfiguration().orientation == Configuration.ORIENTATION_LANDSCAPE;
    }

    private void cycleOrientation() {
        orientationMode = (orientationMode + 1) % 3;
        int requested;
        if (orientationMode == ORIENTATION_LANDSCAPE) {
            requested = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE;
        } else if (orientationMode == ORIENTATION_PORTRAIT) {
            requested = ActivityInfo.SCREEN_ORIENTATION_PORTRAIT;
        } else {
            requested = ActivityInfo.SCREEN_ORIENTATION_SENSOR;
        }
        setRequestedOrientation(requested);
        renderCurrentState(true);
    }

    private void toggleTheme() {
        theme = isLightTheme() ? THEME_DARK : THEME_LIGHT;
        prefs.edit().putString(PREF_THEME, theme).apply();
        applySystemBarTheme();
        renderCurrentState(true);
    }

    private void toggleAudio() {
        audioOn = !audioOn;
        if (!audioOn) {
            stopSpeaking();
        }
        renderCurrentState(true);
    }

    private static final class HttpResult {
        int status;
        String body;
        String setCookie;
        IOException error;
    }

    private HttpResult executeHttp(String method, String path, String jsonBody) {
        HttpResult res = new HttpResult();
        HttpURLConnection conn = null;
        try {
            URL url = new URL(BASE_URL + path);
            conn = (HttpURLConnection) url.openConnection();
            conn.setRequestMethod(method);
            conn.setConnectTimeout(CONNECT_TIMEOUT_MS);
            conn.setReadTimeout(READ_TIMEOUT_MS);
            conn.setUseCaches(false);
            conn.setInstanceFollowRedirects(false);
            if (!sessionCookie.isEmpty()) {
                conn.setRequestProperty("Cookie", sessionCookie);
            }
            if ("POST".equals(method)) {
                conn.setDoOutput(true);
                conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                if (!csrfToken.isEmpty()) {
                    conn.setRequestProperty("X-Director-Csrf", csrfToken);
                }
                byte[] bytes = (jsonBody != null ? jsonBody : "{}").getBytes(StandardCharsets.UTF_8);
                try (OutputStream os = conn.getOutputStream()) {
                    os.write(bytes);
                }
            }
            res.status = conn.getResponseCode();
            res.setCookie = extractSessionCookie(conn.getHeaderFields());
            InputStream stream = res.status >= 400 ? conn.getErrorStream() : conn.getInputStream();
            if (stream != null) {
                StringBuilder sb = new StringBuilder();
                try (BufferedReader br = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8))) {
                    String line;
                    while ((line = br.readLine()) != null) {
                        sb.append(line);
                    }
                }
                res.body = sb.toString();
            } else {
                res.body = "";
            }
        } catch (IOException e) {
            res.error = e;
        } finally {
            if (conn != null) {
                conn.disconnect();
            }
        }
        return res;
    }

    private String extractSessionCookie(Map<String, List<String>> headers) {
        if (headers == null) {
            return "";
        }
        for (Map.Entry<String, List<String>> entry : headers.entrySet()) {
            String key = entry.getKey();
            if (key == null || !"set-cookie".equalsIgnoreCase(key)) {
                continue;
            }
            List<String> values = entry.getValue();
            if (values == null) {
                continue;
            }
            for (String rawHeader : values) {
                if (rawHeader == null) {
                    continue;
                }
                String[] parts = rawHeader.split(";");
                for (String part : parts) {
                    String trimmed = part.trim();
                    if (trimmed.startsWith("gm_director_sid=")) {
                        return trimmed;
                    }
                }
            }
        }
        return "";
    }

    private String formatConnectError(IOException e) {
        if (e == null) {
            return "";
        }
        String cls = e.getClass().getSimpleName();
        String msg = e.getMessage();
        if (msg == null) {
            return cls;
        }
        String clean = msg.replaceAll("[\\r\\n\\t]+", " ").trim();
        clean = clean.replaceAll("https?://[^\\s]+", "localhost");
        clean = clean.replaceAll("/(?:Users|home)/[^\\s]+", "<path>");
        String combined = clean.isEmpty() ? cls : (cls + ": " + clean);
        if (combined.length() > 110) {
            combined = combined.substring(0, 107) + "...";
        }
        return combined;
    }

    private void fetchDirectorSnapshot(final boolean speakError) {
        networkExecutor.execute(() -> {
            final HttpResult res = executeHttp("GET", "/api/director?lang=it", null);
            mainHandler.post(() -> {
                if (res.error != null) {
                    lastConnectError = formatConnectError(res.error);
                    currentViewMode = VIEW_RECONNECT;
                    renderCurrentState(true);
                    scheduleReconnect();
                    return;
                }
                lastConnectError = "";
                if (res.status == 401) {
                    sessionCookie = "";
                    csrfToken = "";
                    currentViewMode = VIEW_PIN;
                    renderCurrentState(true);
                    return;
                }
                if (res.status < 200 || res.status >= 300) {
                    errorMessage = "Errore caricamento dati (HTTP " + res.status + ")";
                    if (speakError) {
                        speakText("Company Director", errorMessage, true);
                    }
                    currentViewMode = VIEW_DASHBOARD;
                    renderCurrentState(true);
                    schedulePoll();
                    return;
                }
                try {
                    JSONObject snap = new JSONObject(res.body);
                    errorMessage = "";
                    currentViewMode = VIEW_DASHBOARD;
                    applySnapshot(snap, res.body);
                } catch (JSONException e) {
                    errorMessage = "Risposta JSON non valida dal server";
                    currentViewMode = VIEW_DASHBOARD;
                    renderCurrentState(true);
                }
                schedulePoll();
            });
        });
    }

    private void submitPin(final String pin, final boolean fromAutoPair) {
        if (authSubmitting) {
            return;
        }
        final String cleanPin = pin != null ? pin.trim() : "";
        if (cleanPin.isEmpty()) {
            return;
        }
        authSubmitting = true;
        pinError = "";
        if (!fromAutoPair) {
            renderCurrentState(true);
        }

        networkExecutor.execute(() -> {
            JSONObject payload = new JSONObject();
            try {
                payload.put("pin", cleanPin);
            } catch (JSONException ignored) {
            }
            final HttpResult res = executeHttp("POST", "/api/auth/pin", payload.toString());
            mainHandler.post(() -> {
                authSubmitting = false;
                if (res.error != null) {
                    lastConnectError = formatConnectError(res.error);
                    currentViewMode = VIEW_RECONNECT;
                    renderCurrentState(true);
                    scheduleReconnect();
                    return;
                }
                lastConnectError = "";
                if (fromAutoPair) {
                    pendingPin = "";
                }
                if (res.status == 429) {
                    pinBuffer = "";
                    pinError = "Troppi tentativi errati. Attendi qualche minuto.";
                    currentViewMode = VIEW_PIN;
                    renderCurrentState(true);
                    return;
                }
                if (res.status < 200 || res.status >= 300) {
                    pinBuffer = "";
                    pinError = "PIN non valido. Riprova.";
                    currentViewMode = VIEW_PIN;
                    renderCurrentState(true);
                    return;
                }
                try {
                    JSONObject data = new JSONObject(res.body);
                    if (!data.optBoolean("ok", false)) {
                        pinBuffer = "";
                        pinError = "PIN non valido. Riprova.";
                        currentViewMode = VIEW_PIN;
                        renderCurrentState(true);
                        return;
                    }
                    if (!res.setCookie.isEmpty()) {
                        sessionCookie = res.setCookie;
                    }
                    csrfToken = data.optString("csrfToken", "");
                    pinBuffer = "";
                    pinError = "";
                    currentViewMode = VIEW_DASHBOARD;
                    fetchDirectorSnapshot(false);
                } catch (JSONException e) {
                    pinBuffer = "";
                    pinError = "Risposta autenticazione non valida.";
                    currentViewMode = VIEW_PIN;
                    renderCurrentState(true);
                }
            });
        });
    }

    private void sendChatHold(final String chatId, final boolean paused) {
        if (actionInFlight || chatId == null || chatId.trim().isEmpty()) {
            return;
        }
        actionInFlight = true;
        errorMessage = "";
        renderCurrentState(true);

        networkExecutor.execute(() -> {
            JSONObject payload = new JSONObject();
            try {
                payload.put("chatId", chatId);
                payload.put("paused", paused);
                payload.put("reason", paused ? "Paused from Company Director" : "");
            } catch (JSONException ignored) {
            }
            final HttpResult res = executeHttp("POST", "/api/chat-hold?lang=it", payload.toString());
            mainHandler.post(() -> {
                actionInFlight = false;
                handleMutationResponse(
                        res,
                        "Director Hold",
                        paused ? "Chat messa in pausa dal Director." : "Ripresa: chat sbloccata.",
                        paused ? "Chat messa in pausa dal Director" : "Ripresa: chat sbloccata",
                        paused ? BANNER_AMBER : BANNER_GREEN,
                        null);
            });
        });
    }

    private void sendToggleGate(final String entityId, final String gateKey) {
        if (actionInFlight || entityId.isEmpty() || gateKey.isEmpty()) {
            return;
        }
        actionInFlight = true;
        selectedCardId = "gate:" + gateKey;
        errorMessage = "";
        renderCurrentState(true);

        networkExecutor.execute(() -> {
            JSONObject payload = new JSONObject();
            try {
                payload.put("entityId", entityId);
                payload.put("gateKey", gateKey);
            } catch (JSONException ignored) {
            }
            final HttpResult res = executeHttp("POST", "/api/gate?lang=it", payload.toString());
            mainHandler.post(() -> {
                actionInFlight = false;
                handleMutationResponse(res, "Cancello", "", "", BANNER_GREEN, gateKey);
            });
        });
    }

    private String decisionYesLabel(String kind) {
        if ("paused_chat".equals(kind)) {
            return "S\u00CC: Riprendi";
        }
        if ("locked_gate".equals(kind)) {
            return "S\u00CC: Sblocca";
        }
        if ("customs_warn".equals(kind)) {
            return "S\u00CC: Ok, visto";
        }
        if ("waiting_human".equals(kind)) {
            return "S\u00CC: Approva";
        }
        return "S\u00CC";
    }

    private String decisionNoLabel(String kind) {
        if ("paused_chat".equals(kind)) {
            return "NO: Resta ferma";
        }
        if ("locked_gate".equals(kind)) {
            return "NO: Resta bloccato";
        }
        if ("customs_warn".equals(kind)) {
            return "NO: Ferma Regia";
        }
        if ("waiting_human".equals(kind)) {
            return "NO: Pausa";
        }
        return "NO";
    }

    private String decisionFeedbackMessage(String kind, String decision) {
        boolean approve = "approve".equals(decision);
        if ("customs_warn".equals(kind)) {
            return approve ? "Confermato: avviso Dogana archiviato" : "Regia fermata per avviso Dogana";
        }
        if ("locked_gate".equals(kind)) {
            return approve ? "Cancello sbloccato" : "Confermato: cancello resta bloccato";
        }
        if ("paused_chat".equals(kind)) {
            return approve ? "Ripresa: chat sbloccata" : "Confermato: chat resta in pausa";
        }
        return approve ? "Approvato: chat attiva" : "Pausa: chat fermata";
    }

    private void sendDecision(
            final String kind,
            final String chatId,
            final String entityId,
            final String gateKey,
            final int modifiedFiles,
            final String decision) {
        if (actionInFlight) {
            return;
        }
        actionInFlight = true;
        errorMessage = "";
        renderCurrentState(true);

        networkExecutor.execute(() -> {
            JSONObject payload = new JSONObject();
            try {
                if (!kind.isEmpty()) {
                    payload.put("kind", kind);
                }
                if (!chatId.isEmpty()) {
                    payload.put("chatId", chatId);
                }
                if (!entityId.isEmpty()) {
                    payload.put("entityId", entityId);
                }
                if (!gateKey.isEmpty()) {
                    payload.put("gateKey", gateKey);
                }
                if ("customs_warn".equals(kind)) {
                    payload.put("modifiedFiles", modifiedFiles);
                }
                payload.put("decision", decision);
            } catch (JSONException ignored) {
            }
            final HttpResult res = executeHttp("POST", "/api/decision?lang=it", payload.toString());
            mainHandler.post(() -> {
                actionInFlight = false;
                String feedback = decisionFeedbackMessage(kind, decision);
                int tone = "approve".equals(decision) ? BANNER_GREEN : BANNER_AMBER;
                handleMutationResponse(res, "Company Director", feedback, feedback, tone, null);
            });
        });
    }

    private void handleMutationResponse(
            HttpResult res,
            String fallbackLabel,
            String feedbackText,
            String bannerText,
            int bannerTone,
            String gateVoiceKey) {
        if (res.error != null) {
            lastConnectError = formatConnectError(res.error);
            currentViewMode = VIEW_RECONNECT;
            renderCurrentState(true);
            scheduleReconnect();
            return;
        }
        lastConnectError = "";
        if (res.status == 401) {
            sessionCookie = "";
            csrfToken = "";
            currentViewMode = VIEW_PIN;
            renderCurrentState(true);
            return;
        }
        if (res.status < 200 || res.status >= 300) {
            errorMessage = "Operazione non riuscita (HTTP " + res.status + ")";
            showActionBanner(errorMessage, BANNER_RED, true);
            speakText(fallbackLabel, errorMessage, true);
            renderCurrentState(true);
            return;
        }
        try {
            JSONObject respJson = new JSONObject(res.body);
            JSONObject snap = respJson.optJSONObject("snapshot");
            String resolvedBannerText = bannerText;
            int resolvedBannerTone = bannerTone;
            if (snap != null) {
                String snapStr = snap.toString();
                applySnapshot(snap, snapStr);
                if (gateVoiceKey != null && !gateVoiceKey.isEmpty()) {
                    JSONObject ent = findCurrentEntity();
                    if (ent != null) {
                        JSONArray gates = ent.optJSONArray("gates_list");
                        if (gates != null) {
                            for (int i = 0; i < gates.length(); i++) {
                                JSONObject g = gates.optJSONObject(i);
                                if (g != null && gateVoiceKey.equals(g.optString("key"))) {
                                    boolean locked = g.optBoolean("locked", true);
                                    String gTitle = g.optString("title", "Cancello");
                                    resolvedBannerText = (locked ? "Cancello bloccato: " : "Cancello sbloccato: ") + gTitle;
                                    resolvedBannerTone = locked ? BANNER_AMBER : BANNER_GREEN;
                                    speakText(
                                            gTitle,
                                            locked ? g.optString("voice_locked", "") : g.optString("voice_unlocked", ""),
                                            true);
                                    break;
                                }
                            }
                        }
                    }
                    if (resolvedBannerText.isEmpty()) {
                        boolean lockedFallback = respJson.optBoolean("locked", true);
                        resolvedBannerText = lockedFallback ? "Cancello bloccato" : "Cancello sbloccato";
                        resolvedBannerTone = lockedFallback ? BANNER_AMBER : BANNER_GREEN;
                    }
                } else if (!feedbackText.isEmpty()) {
                    speakText(fallbackLabel, feedbackText, true);
                }
                showActionBanner(resolvedBannerText, resolvedBannerTone, !audioOn);
                renderCurrentState(true);
            } else {
                if (!feedbackText.isEmpty()) {
                    speakText(fallbackLabel, feedbackText, true);
                }
                showActionBanner(resolvedBannerText, resolvedBannerTone, !audioOn);
                fetchDirectorSnapshot(false);
            }
        } catch (JSONException e) {
            errorMessage = "Risposta non valida dal server";
            showActionBanner(errorMessage, BANNER_RED, true);
            renderCurrentState(true);
        }
    }

    private void applySnapshot(JSONObject snap, String raw) {
        snapshotJson = snap;
        lastSnapshotRaw = raw != null ? raw : snap.toString();
        resolveCurrentEntity(snap);
        if (!voiceInitialized) {
            JSONObject current = findCurrentEntity();
            if (current != null) {
                voiceLabel = current.optString("welcome_title", "Company Director");
                voiceText = "Tocca qualsiasi scheda, decisione S\u00CC/NO, cancello o Dogana per ascoltare cosa succede.";
            } else {
                voiceLabel = "Guida Vocale Pronta";
                voiceText = "Al momento non ci sono Regie attive registrate.";
            }
        }
        renderCurrentState(false);
    }

    private JSONObject resolveCurrentEntity(JSONObject snap) {
        if (snap == null) {
            currentEntityId = "";
            return null;
        }
        JSONArray entities = snap.optJSONArray("entities");
        if (entities == null || entities.length() == 0) {
            currentEntityId = "";
            return null;
        }
        if (userSelectedEntity && !currentEntityId.isEmpty()) {
            JSONObject kept = findEntityById(entities, currentEntityId);
            if (kept != null) {
                return kept;
            }
        }
        String suggested = snap.optString("active_entity_id", "");
        if (!suggested.isEmpty()) {
            JSONObject sugObj = findEntityById(entities, suggested);
            if (sugObj != null) {
                currentEntityId = sugObj.optString("entity_id", "");
                return sugObj;
            }
        }
        if (!currentEntityId.isEmpty()) {
            JSONObject existing = findEntityById(entities, currentEntityId);
            if (existing != null) {
                return existing;
            }
        }
        JSONObject first = entities.optJSONObject(0);
        currentEntityId = first != null ? first.optString("entity_id", "") : "";
        return first;
    }

    private JSONObject findEntityById(JSONArray entities, String id) {
        if (entities == null || id == null || id.isEmpty()) {
            return null;
        }
        for (int i = 0; i < entities.length(); i++) {
            JSONObject obj = entities.optJSONObject(i);
            if (obj != null && id.equals(obj.optString("entity_id", ""))) {
                return obj;
            }
        }
        return null;
    }

    private JSONObject findCurrentEntity() {
        if (snapshotJson == null) {
            return null;
        }
        return resolveCurrentEntity(snapshotJson);
    }

    private void renderCurrentState(boolean force) {
        dashboardContainer.setVisibility(currentViewMode == VIEW_DASHBOARD ? View.VISIBLE : View.GONE);
        pinScroll.setVisibility(currentViewMode == VIEW_PIN ? View.VISIBLE : View.GONE);
        reconnectScroll.setVisibility(currentViewMode == VIEW_RECONNECT ? View.VISIBLE : View.GONE);

        if (currentViewMode == VIEW_PIN) {
            renderPinView();
            return;
        }
        if (currentViewMode == VIEW_RECONNECT) {
            renderReconnectView();
            return;
        }

        String sig = buildRenderSignature();
        if (!force && sig.equals(lastRenderSignature)) {
            return;
        }
        lastRenderSignature = sig;

        final boolean landscape = isLandscapeOrientation();
        if (landscape) {
            final int prevLeftY = leftPaneScroll.getScrollY();
            final int prevRightY = rightPaneScroll.getScrollY();
            dashboardScroll.setVisibility(View.GONE);
            landscapeColumnsRow.setVisibility(View.VISIBLE);
            renderTopBar();
            renderDashboardContent(true);
            leftPaneScroll.post(() -> leftPaneScroll.scrollTo(0, prevLeftY));
            rightPaneScroll.post(() -> rightPaneScroll.scrollTo(0, prevRightY));
        } else {
            final int prevScrollY = dashboardScroll.getScrollY();
            landscapeColumnsRow.setVisibility(View.GONE);
            dashboardScroll.setVisibility(View.VISIBLE);
            renderTopBar();
            renderDashboardContent(false);
            dashboardScroll.post(() -> dashboardScroll.scrollTo(0, prevScrollY));
        }
    }

    private String buildRenderSignature() {
        Configuration cfg = getResources().getConfiguration();
        return theme
                + "|" + audioOn
                + "|" + orientationMode
                + "|" + cfg.orientation
                + "|" + cfg.screenWidthDp
                + "|" + currentEntityId
                + "|" + selectedCardId
                + "|" + voiceLabel
                + "|" + voiceText
                + "|" + actionInFlight
                + "|" + errorMessage
                + "|" + actionBannerText
                + "|" + actionBannerTone
                + "|" + lastSnapshotRaw;
    }

    private void renderTopBar() {
        topBarContainer.removeAllViews();
        topBarContainer.setBackgroundColor(colorBg());

        Configuration cfg = getResources().getConfiguration();
        boolean isLandscape = cfg.orientation == Configuration.ORIENTATION_LANDSCAPE;
        boolean wideHeader = isLandscape && cfg.screenWidthDp >= 560;

        if (wideHeader) {
            topBarContainer.setPadding(dp(12), dp(8), dp(12), dp(0));

            LinearLayout headerRow = new LinearLayout(this);
            headerRow.setOrientation(LinearLayout.HORIZONTAL);
            headerRow.setGravity(Gravity.CENTER_VERTICAL);

            TextView titleTv = new TextView(this);
            titleTv.setText("Company Director");
            titleTv.setTextColor(colorText());
            titleTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
            titleTv.setTypeface(Typeface.DEFAULT_BOLD);
            titleTv.setSingleLine(true);
            titleTv.setEllipsize(TextUtils.TruncateAt.END);
            LinearLayout.LayoutParams titleLp = new LinearLayout.LayoutParams(
                    0,
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                    1f);
            titleLp.rightMargin = dp(8);
            headerRow.addView(titleTv, titleLp);

            headerRow.addView(buildActionButtonsRow(true), new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT));

            topBarContainer.addView(headerRow, new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT));
        } else {
            topBarContainer.setPadding(dp(14), dp(10), dp(14), dp(0));

            LinearLayout titleRow = new LinearLayout(this);
            titleRow.setOrientation(LinearLayout.HORIZONTAL);
            titleRow.setGravity(Gravity.CENTER_VERTICAL);

            TextView titleTv = new TextView(this);
            titleTv.setText("Company Director");
            titleTv.setTextColor(colorText());
            titleTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 17);
            titleTv.setTypeface(Typeface.DEFAULT_BOLD);
            titleTv.setSingleLine(true);
            titleTv.setEllipsize(TextUtils.TruncateAt.END);
            titleRow.addView(titleTv, new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT));

            topBarContainer.addView(titleRow, new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT));

            HorizontalScrollView btnScroll = new HorizontalScrollView(this);
            btnScroll.setHorizontalScrollBarEnabled(false);
            LinearLayout.LayoutParams scrollLp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT);
            scrollLp.topMargin = dp(8);

            btnScroll.addView(buildActionButtonsRow(false));
            topBarContainer.addView(btnScroll, scrollLp);
        }

        JSONArray entities = snapshotJson != null ? snapshotJson.optJSONArray("entities") : null;
        if (entities != null && entities.length() > 0) {
            HorizontalScrollView entityStrip = buildEntitySelectorBar(entities, isLandscape);
            LinearLayout.LayoutParams entLp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT);
            entLp.topMargin = dp(isLandscape ? 6 : 8);
            topBarContainer.addView(entityStrip, entLp);
        }

        if (!actionBannerText.isEmpty()) {
            LinearLayout.LayoutParams banLp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT);
            banLp.topMargin = dp(isLandscape ? 6 : 8);
            topBarContainer.addView(buildActionBannerView(isLandscape), banLp);
        }

        View divider = new View(this);
        divider.setBackgroundColor(colorBorder());
        LinearLayout.LayoutParams divLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                dp(1));
        divLp.topMargin = dp(isLandscape ? 6 : 8);
        topBarContainer.addView(divider, divLp);
    }

    private LinearLayout buildActionBannerView(boolean compact) {
        int borderColor;
        int fillColor;
        if (actionBannerTone == BANNER_RED) {
            borderColor = colorRed();
            fillColor = Color.argb(48, 239, 68, 68);
        } else if (actionBannerTone == BANNER_AMBER) {
            borderColor = colorAmber();
            fillColor = Color.argb(46, 245, 158, 11);
        } else {
            borderColor = colorGreen();
            fillColor = Color.argb(46, 16, 185, 129);
        }

        LinearLayout strip = new LinearLayout(this);
        strip.setOrientation(LinearLayout.HORIZONTAL);
        strip.setGravity(Gravity.CENTER_VERTICAL);
        strip.setPadding(dp(12), dp(compact ? 6 : 8), dp(12), dp(compact ? 6 : 8));
        strip.setBackground(roundedBox(fillColor, borderColor, 10, 1));

        View dot = new View(this);
        dot.setBackground(circleDot(borderColor));
        LinearLayout.LayoutParams dotLp = new LinearLayout.LayoutParams(dp(8), dp(8));
        dotLp.rightMargin = dp(8);
        strip.addView(dot, dotLp);

        TextView msgTv = new TextView(this);
        msgTv.setText(actionBannerText);
        msgTv.setTextColor(colorText());
        msgTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, compact ? 12 : 12.5f);
        msgTv.setTypeface(Typeface.DEFAULT_BOLD);
        strip.addView(msgTv, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        strip.setOnClickListener(v -> {
            mainHandler.removeCallbacks(clearActionBannerRunnable);
            actionBannerText = "";
            renderCurrentState(true);
        });
        return strip;
    }

    private LinearLayout buildActionButtonsRow(boolean compact) {
        LinearLayout btnRow = new LinearLayout(this);
        btnRow.setOrientation(LinearLayout.HORIZONTAL);
        btnRow.setGravity(Gravity.CENTER_VERTICAL);
        int gapDp = compact ? 6 : 8;

        Button themeBtn = makePillButton(isLightTheme() ? "Tema: Giorno" : "Tema: Notte", false, compact);
        themeBtn.setOnClickListener(v -> {
            vibrateMs(15);
            toggleTheme();
        });
        btnRow.addView(themeBtn, pillParams(0));

        Button audioBtn = makePillButton(audioOn ? "Audio: ON" : "Audio: OFF", audioOn, compact);
        audioBtn.setOnClickListener(v -> {
            vibrateMs(15);
            toggleAudio();
        });
        btnRow.addView(audioBtn, pillParams(gapDp));

        Button rotateBtn = makePillButton(orientationButtonText(), false, compact);
        rotateBtn.setOnClickListener(v -> {
            vibrateMs(20);
            cycleOrientation();
        });
        btnRow.addView(rotateBtn, pillParams(gapDp));

        Button refreshBtn = makePillButton("Aggiorna", false, compact);
        refreshBtn.setOnClickListener(v -> {
            vibrateMs(15);
            fetchDirectorSnapshot(true);
        });
        btnRow.addView(refreshBtn, pillParams(gapDp));

        return btnRow;
    }

    private LinearLayout.LayoutParams pillParams(int leftMarginDp) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.leftMargin = dp(leftMarginDp);
        return lp;
    }

    private Button makePillButton(String text, boolean primary, boolean compact) {
        Button btn = new Button(this);
        btn.setText(text);
        btn.setAllCaps(false);
        btn.setSingleLine(true);
        btn.setTextColor(primary ? Color.parseColor("#FFFFFF") : colorText());
        btn.setTextSize(TypedValue.COMPLEX_UNIT_SP, compact ? 11 : 12);
        btn.setTypeface(Typeface.DEFAULT_BOLD);
        btn.setMinWidth(0);
        btn.setMinimumWidth(0);
        int minH = dp(compact ? 34 : 38);
        btn.setMinHeight(minH);
        btn.setMinimumHeight(minH);
        int hPad = dp(compact ? 9 : 11);
        int vPad = dp(compact ? 4 : 6);
        btn.setPadding(hPad, vPad, hPad, vPad);
        int bg = primary ? colorAccent() : colorCard();
        int border = primary ? colorBorderActive() : colorBorder();
        btn.setBackground(roundedBox(bg, border, 10, 1));
        return btn;
    }

    private void renderDashboardContent(boolean landscape) {
        JSONObject entity = findCurrentEntity();

        if (landscape) {
            leftPaneContent.removeAllViews();
            rightPaneContent.removeAllViews();

            if (!errorMessage.isEmpty()) {
                leftPaneContent.addView(buildErrorBanner(), blockParams(0, 8));
            }

            leftPaneContent.addView(buildVoiceRecapCard(), blockParams(0, 8));

            if (entity == null) {
                leftPaneContent.addView(buildEmptyStateCard(), blockParams(0, 8));
                rightPaneContent.addView(buildEmptyStateCard(), blockParams(0, 8));
            } else {
                leftPaneContent.addView(buildExecutiveRecapCard(entity, true), blockParams(0, 10));

                leftPaneContent.addView(makeSectionLabel("Cancelli e Dogana"), blockParams(2, 6));
                leftPaneContent.addView(buildGatesAndCustomsSection(entity), blockParams(0, 10));

                rightPaneContent.addView(makeSectionLabel("Gerarchia (Director -> Regie -> Figli)"), blockParams(0, 6));
                rightPaneContent.addView(buildHierarchySection(entity), blockParams(0, 10));

                JSONArray convoys = entity.optJSONArray("convoys");
                if (convoys != null && convoys.length() > 0) {
                    rightPaneContent.addView(makeSectionLabel("Pacchi tra Regie"), blockParams(2, 6));
                    for (int i = 0; i < convoys.length(); i++) {
                        JSONObject conv = convoys.optJSONObject(i);
                        if (conv != null) {
                            rightPaneContent.addView(buildConvoyCard(conv), blockParams(0, 8));
                        }
                    }
                }
            }

            TextView footer = new TextView(this);
            footer.setText("Muro Zero-Leak attivo tra aziende diverse — Zero consumi in pausa");
            footer.setTextColor(colorMuted());
            footer.setTextSize(TypedValue.COMPLEX_UNIT_SP, 10);
            footer.setGravity(Gravity.CENTER_HORIZONTAL);
            leftPaneContent.addView(footer, blockParams(4, 8));
            return;
        }

        dashboardContent.removeAllViews();

        if (!errorMessage.isEmpty()) {
            dashboardContent.addView(buildErrorBanner(), blockParams(0, 10));
        }

        dashboardContent.addView(buildVoiceRecapCard(), blockParams(0, 10));

        if (entity == null) {
            dashboardContent.addView(buildEmptyStateCard(), blockParams(0, 12));
        } else {
            dashboardContent.addView(buildExecutiveRecapCard(entity, false), blockParams(0, 12));

            dashboardContent.addView(makeSectionLabel("Gerarchia (Director -> Regie -> Figli)"), blockParams(2, 8));
            dashboardContent.addView(buildHierarchySection(entity), blockParams(0, 14));

            JSONArray convoys = entity.optJSONArray("convoys");
            if (convoys != null && convoys.length() > 0) {
                dashboardContent.addView(makeSectionLabel("Pacchi tra Regie"), blockParams(2, 8));
                for (int i = 0; i < convoys.length(); i++) {
                    JSONObject conv = convoys.optJSONObject(i);
                    if (conv != null) {
                        dashboardContent.addView(buildConvoyCard(conv), blockParams(0, 8));
                    }
                }
            }

            dashboardContent.addView(makeSectionLabel("Cancelli e Dogana"), blockParams(2, 8));
            dashboardContent.addView(buildGatesAndCustomsSection(entity), blockParams(0, 14));
        }

        TextView footer = new TextView(this);
        footer.setText("Muro Zero-Leak attivo tra aziende diverse — Zero consumi in pausa");
        footer.setTextColor(colorMuted());
        footer.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        footer.setGravity(Gravity.CENTER_HORIZONTAL);
        dashboardContent.addView(footer, blockParams(6, 12));
    }

    private LinearLayout.LayoutParams blockParams(int topDp, int bottomDp) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(topDp);
        lp.bottomMargin = dp(bottomDp);
        return lp;
    }

    private LinearLayout buildErrorBanner() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.HORIZONTAL);
        box.setGravity(Gravity.CENTER_VERTICAL);
        box.setPadding(dp(12), dp(10), dp(12), dp(10));
        box.setBackground(roundedBox(Color.argb(40, 239, 68, 68), colorRed(), 10, 1));

        TextView msg = new TextView(this);
        msg.setText(errorMessage);
        msg.setTextColor(colorText());
        msg.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        box.addView(msg, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        Button close = new Button(this);
        close.setText("Chiudi");
        close.setAllCaps(false);
        close.setTextColor(colorText());
        close.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        close.setMinHeight(dp(36));
        close.setMinimumHeight(dp(36));
        close.setPadding(dp(10), dp(4), dp(10), dp(4));
        close.setBackground(roundedBox(Color.TRANSPARENT, colorRed(), 8, 1));
        close.setOnClickListener(v -> {
            errorMessage = "";
            renderCurrentState(true);
        });
        box.addView(close);
        return box;
    }

    private LinearLayout buildVoiceRecapCard() {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(14), dp(12), dp(14), dp(12));
        card.setBackground(roundedBox(colorCard(), colorBorderActive(), 12, 1));

        TextView lbl = new TextView(this);
        lbl.setText(voiceLabel.toUpperCase(Locale.ITALIAN));
        lbl.setTextColor(Color.parseColor("#38BDF8"));
        lbl.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        lbl.setTypeface(Typeface.DEFAULT_BOLD);
        card.addView(lbl);

        TextView body = new TextView(this);
        body.setText(voiceText);
        body.setTextColor(colorText());
        body.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        LinearLayout.LayoutParams bodyLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        bodyLp.topMargin = dp(4);
        card.addView(body, bodyLp);

        card.setOnClickListener(v -> {
            vibrateMs(15);
            speakText(voiceLabel, voiceText, true);
        });
        return card;
    }

    private HorizontalScrollView buildEntitySelectorBar(JSONArray entities, boolean compact) {
        HorizontalScrollView scroll = new HorizontalScrollView(this);
        scroll.setHorizontalScrollBarEnabled(false);
        scroll.setFillViewport(false);

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);

        for (int i = 0; i < entities.length(); i++) {
            final JSONObject ent = entities.optJSONObject(i);
            if (ent == null) {
                continue;
            }
            final String entId = ent.optString("entity_id", "");
            final String entName = ent.optString("entity_name", "Entita");
            final String tabMeta = ent.optString("tab_meta", "");
            boolean active = entId.equals(currentEntityId);

            LinearLayout tab = new LinearLayout(this);
            tab.setOrientation(LinearLayout.VERTICAL);
            tab.setPadding(dp(compact ? 12 : 14), dp(compact ? 6 : 9), dp(compact ? 12 : 14), dp(compact ? 6 : 9));
            tab.setMinimumHeight(dp(compact ? 36 : 44));
            tab.setBackground(roundedBox(
                    active ? colorCardSelected() : colorCard(),
                    active ? colorBorderActive() : colorBorder(),
                    10,
                    1));

            TextView nameTv = new TextView(this);
            nameTv.setText(entName);
            nameTv.setTextColor(colorText());
            nameTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, compact ? 12 : 13);
            nameTv.setTypeface(Typeface.DEFAULT_BOLD);
            nameTv.setSingleLine(false);
            nameTv.setMaxLines(2);
            nameTv.setHorizontallyScrolling(false);
            nameTv.setEllipsize(null);
            tab.addView(nameTv, new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT));

            if (!tabMeta.isEmpty()) {
                TextView metaTv = new TextView(this);
                metaTv.setText(tabMeta);
                metaTv.setTextColor(colorMuted());
                metaTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, compact ? 10 : 11);
                metaTv.setSingleLine(false);
                metaTv.setMaxLines(2);
                metaTv.setHorizontallyScrolling(false);
                metaTv.setEllipsize(null);
                LinearLayout.LayoutParams mlp = new LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT);
                mlp.topMargin = dp(1);
                tab.addView(metaTv, mlp);
            }

            tab.setOnClickListener(v -> {
                vibrateMs(15);
                currentEntityId = entId;
                userSelectedEntity = true;
                selectedCardId = "";
                speakText(
                        ent.optString("welcome_title", entName),
                        ent.optString("welcome_voice", ""),
                        true);
                renderCurrentState(true);
            });

            LinearLayout.LayoutParams tabLp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT);
            if (i > 0) {
                tabLp.leftMargin = dp(8);
            }
            row.addView(tab, tabLp);
        }

        scroll.addView(row, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));
        return scroll;
    }

    private LinearLayout buildExecutiveRecapCard(final JSONObject entity, boolean compact) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(compact ? 10 : 12), dp(compact ? 10 : 12), dp(compact ? 10 : 12), dp(compact ? 10 : 12));
        card.setBackground(roundedBox(colorCard(), colorBorder(), 12, 1));

        JSONObject roll = entity.optJSONObject("rollups");
        JSONArray regieArr = entity.optJSONArray("regie");
        JSONArray queue = entity.optJSONArray("decisions_queue");
        int regieCount = roll != null ? roll.optInt("regie_count", regieArr != null ? regieArr.length() : 0) : 0;
        int childrenCount = roll != null ? roll.optInt("active_children_count", 0) : 0;
        int pausedCount = roll != null ? roll.optInt("paused_count", 0) : 0;
        int decisionsCount = roll != null ? roll.optInt("pending_decisions_count", queue != null ? queue.length() : 0) : 0;

        int kpiGap = compact ? 4 : 6;
        LinearLayout kpiRow = new LinearLayout(this);
        kpiRow.setOrientation(LinearLayout.HORIZONTAL);
        kpiRow.addView(buildKpiTile(String.valueOf(regieCount), "Regie", compact), kpiParams(0));
        kpiRow.addView(buildKpiTile(String.valueOf(childrenCount), "Figli", compact), kpiParams(kpiGap));
        kpiRow.addView(buildKpiTile(String.valueOf(pausedCount), "In pausa", compact), kpiParams(kpiGap));
        kpiRow.addView(buildKpiTile(String.valueOf(decisionsCount), "Decisioni", compact), kpiParams(kpiGap));
        card.addView(kpiRow);

        View sep = new View(this);
        sep.setBackgroundColor(colorBorder());
        LinearLayout.LayoutParams sepLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                dp(1));
        sepLp.topMargin = dp(10);
        sepLp.bottomMargin = dp(10);
        card.addView(sep, sepLp);

        if (queue != null && queue.length() > 0) {
            final JSONObject top = queue.optJSONObject(0);
            if (top != null) {
                LinearLayout headerRow = new LinearLayout(this);
                headerRow.setOrientation(LinearLayout.HORIZONTAL);

                TextView kicker = new TextView(this);
                kicker.setText("PRIORIT\u00C0 DECISIONE");
                kicker.setTextColor(colorAmber());
                kicker.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
                kicker.setTypeface(Typeface.DEFAULT_BOLD);
                headerRow.addView(kicker, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

                TextView counter = new TextView(this);
                counter.setText("1 / " + queue.length());
                counter.setTextColor(colorMuted());
                counter.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
                counter.setTypeface(Typeface.DEFAULT_BOLD);
                headerRow.addView(counter);
                card.addView(headerRow);

                final String decTitle = top.optString("title", "Decisione richiesta");
                final String decSummary = top.optString("summary", "");
                final String decVoice = top.optString("voice", decSummary);
                final String decKind = top.optString("kind", "");
                final String decChatId = top.optString("chat_id", "");
                final String decEntityId = top.optString("entity_id", entity.optString("entity_id", ""));
                final String decGateKey = top.optString("gate_key", "");
                JSONObject customsObj = entity.optJSONObject("customs");
                int fallbackModFiles = customsObj != null ? customsObj.optInt("total_modified_files", -1) : -1;
                final int decModifiedFiles = top.has("modified_files")
                        ? top.optInt("modified_files", fallbackModFiles)
                        : fallbackModFiles;

                TextView titleTv = new TextView(this);
                titleTv.setText(decTitle);
                titleTv.setTextColor(colorText());
                titleTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
                titleTv.setTypeface(Typeface.DEFAULT_BOLD);
                LinearLayout.LayoutParams tLp = new LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT);
                tLp.topMargin = dp(4);
                card.addView(titleTv, tLp);

                TextView sumTv = new TextView(this);
                sumTv.setText(decSummary);
                sumTv.setTextColor(colorTextSoft());
                sumTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
                LinearLayout.LayoutParams sLp = new LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT);
                sLp.topMargin = dp(3);
                card.addView(sumTv, sLp);

                card.setOnClickListener(v -> {
                    vibrateMs(15);
                    speakText(decTitle, decVoice, true);
                    renderCurrentState(true);
                });

                LinearLayout actionsRow = new LinearLayout(this);
                actionsRow.setOrientation(LinearLayout.HORIZONTAL);
                actionsRow.setBaselineAligned(false);
                LinearLayout.LayoutParams actLp = new LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT);
                actLp.topMargin = dp(10);

                Button yesBtn = new Button(this);
                yesBtn.setText(decisionYesLabel(decKind));
                yesBtn.setAllCaps(false);
                yesBtn.setSingleLine(false);
                yesBtn.setMaxLines(2);
                yesBtn.setHorizontallyScrolling(false);
                yesBtn.setGravity(Gravity.CENTER);
                yesBtn.setTextColor(colorText());
                yesBtn.setTextSize(TypedValue.COMPLEX_UNIT_SP, compact ? 12.5f : 13f);
                yesBtn.setTypeface(Typeface.DEFAULT_BOLD);
                yesBtn.setPadding(dp(8), dp(6), dp(8), dp(6));
                yesBtn.setMinHeight(dp(48));
                yesBtn.setMinimumHeight(dp(48));
                yesBtn.setEnabled(!actionInFlight);
                yesBtn.setBackground(roundedBox(Color.argb(56, 16, 185, 129), colorGreen(), 10, 1));
                yesBtn.setOnClickListener(v -> {
                    vibrateMs(25);
                    sendDecision(decKind, decChatId, decEntityId, decGateKey, decModifiedFiles, "approve");
                });
                actionsRow.addView(yesBtn, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f));

                Button noBtn = new Button(this);
                noBtn.setText(decisionNoLabel(decKind));
                noBtn.setAllCaps(false);
                noBtn.setSingleLine(false);
                noBtn.setMaxLines(2);
                noBtn.setHorizontallyScrolling(false);
                noBtn.setGravity(Gravity.CENTER);
                noBtn.setTextColor(colorText());
                noBtn.setTextSize(TypedValue.COMPLEX_UNIT_SP, compact ? 12.5f : 13f);
                noBtn.setTypeface(Typeface.DEFAULT_BOLD);
                noBtn.setPadding(dp(8), dp(6), dp(8), dp(6));
                noBtn.setMinHeight(dp(48));
                noBtn.setMinimumHeight(dp(48));
                noBtn.setEnabled(!actionInFlight);
                noBtn.setBackground(roundedBox(Color.argb(52, 239, 68, 68), colorRed(), 10, 1));
                noBtn.setOnClickListener(v -> {
                    vibrateMs(25);
                    sendDecision(decKind, decChatId, decEntityId, decGateKey, decModifiedFiles, "reject");
                });
                LinearLayout.LayoutParams noLp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f);
                noLp.leftMargin = dp(8);
                actionsRow.addView(noBtn, noLp);

                card.addView(actionsRow, actLp);
            }
        } else {
            TextView calmTv = new TextView(this);
            calmTv.setText("Tutto allineato: nessuna decisione urgente");
            calmTv.setTextColor(colorGreen());
            calmTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
            calmTv.setTypeface(Typeface.DEFAULT_BOLD);
            card.addView(calmTv);
        }

        return card;
    }

    private LinearLayout.LayoutParams kpiParams(int leftMarginDp) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        lp.leftMargin = dp(leftMarginDp);
        return lp;
    }

    private LinearLayout buildKpiTile(String value, String label, boolean compact) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER_HORIZONTAL);
        box.setPadding(dp(compact ? 3 : 6), dp(compact ? 6 : 8), dp(compact ? 3 : 6), dp(compact ? 6 : 8));
        box.setBackground(roundedBox(colorCardChild(), colorBorder(), 9, 1));

        TextView vTv = new TextView(this);
        vTv.setText(value);
        vTv.setTextColor(colorText());
        vTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, compact ? 15 : 16);
        vTv.setTypeface(Typeface.DEFAULT_BOLD);
        box.addView(vTv);

        TextView lTv = new TextView(this);
        lTv.setText(label);
        lTv.setTextColor(colorMuted());
        lTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, compact ? 9.5f : 10f);
        lTv.setSingleLine(true);
        lTv.setEllipsize(TextUtils.TruncateAt.END);
        box.addView(lTv);

        return box;
    }

    private LinearLayout buildHierarchySection(JSONObject entity) {
        LinearLayout container = new LinearLayout(this);
        container.setOrientation(LinearLayout.VERTICAL);

        final String entityId = entity.optString("entity_id", "");
        final JSONObject dir = entity.optJSONObject("director");
        if (dir != null) {
            final String dirCardId = "director:" + entityId;
            final String dirName = dir.optString("name", "Company Director");
            final String dirGoal = dir.optString("goal", "");
            final String dirVoice = dir.optString("voice", dirGoal);
            final JSONObject dirMem = dir.optJSONObject("memory");
            boolean selected = dirCardId.equals(selectedCardId);

            LinearLayout dirCard = new LinearLayout(this);
            dirCard.setOrientation(LinearLayout.VERTICAL);
            dirCard.setPadding(dp(12), dp(12), dp(12), dp(12));
            dirCard.setBackground(roundedBox(
                    selected ? colorCardSelected() : colorCard(),
                    selected ? colorBorderActive() : colorBorder(),
                    12,
                    1));

            LinearLayout top = new LinearLayout(this);
            top.setOrientation(LinearLayout.HORIZONTAL);
            top.setGravity(Gravity.CENTER_VERTICAL);

            View dot = new View(this);
            dot.setBackground(circleDot(Color.parseColor("#38BDF8")));
            LinearLayout.LayoutParams dotLp = new LinearLayout.LayoutParams(dp(10), dp(10));
            dotLp.rightMargin = dp(8);
            top.addView(dot, dotLp);

            TextView nameTv = new TextView(this);
            nameTv.setText(dirName);
            nameTv.setTextColor(colorText());
            nameTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
            nameTv.setTypeface(Typeface.DEFAULT_BOLD);
            top.addView(nameTv, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

            TextView roleTag = new TextView(this);
            roleTag.setText("**D");
            roleTag.setTextColor(Color.parseColor("#38BDF8"));
            roleTag.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
            roleTag.setTypeface(Typeface.DEFAULT_BOLD);
            top.addView(roleTag);

            dirCard.addView(top);

            if (!dirGoal.isEmpty()) {
                TextView goalTv = new TextView(this);
                goalTv.setText(dirGoal);
                goalTv.setTextColor(colorMuted());
                goalTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
                LinearLayout.LayoutParams gLp = new LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT);
                gLp.topMargin = dp(6);
                dirCard.addView(goalTv, gLp);
            }

            dirCard.addView(buildMemoryBar(dirMem), blockParams(8, 0));
            dirCard.setOnClickListener(v -> {
                vibrateMs(15);
                selectedCardId = dirCardId;
                speakText(dirName, dirVoice, true);
                renderCurrentState(true);
            });
            container.addView(dirCard);
        }

        JSONArray regie = entity.optJSONArray("regie");
        if (regie == null || regie.length() == 0) {
            LinearLayout emptyRegie = new LinearLayout(this);
            emptyRegie.setOrientation(LinearLayout.VERTICAL);
            emptyRegie.setPadding(dp(12), dp(12), dp(12), dp(12));
            emptyRegie.setBackground(roundedBox(colorCard(), colorBorder(), 12, 1));

            TextView t = new TextView(this);
            t.setText("Nessuna Regia collegata");
            t.setTextColor(colorText());
            t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
            t.setTypeface(Typeface.DEFAULT_BOLD);
            emptyRegie.addView(t);

            TextView s = new TextView(this);
            s.setText("Avvia una Regia God Mode per monitorarne la memoria e i lavoratori figli.");
            s.setTextColor(colorMuted());
            s.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
            emptyRegie.addView(s, blockParams(4, 0));

            container.addView(emptyRegie, blockParams(10, 0));
            return container;
        }

        for (int i = 0; i < regie.length(); i++) {
            JSONObject r = regie.optJSONObject(i);
            if (r == null) {
                continue;
            }
            container.addView(buildRegiaBranch(r), blockParams(10, 0));
        }

        return container;
    }

    private LinearLayout buildRegiaBranch(final JSONObject r) {
        LinearLayout branchRow = new LinearLayout(this);
        branchRow.setOrientation(LinearLayout.HORIZONTAL);

        View rail = new View(this);
        rail.setBackgroundColor(Color.parseColor("#38BDF8"));
        LinearLayout.LayoutParams railLp = new LinearLayout.LayoutParams(dp(3), ViewGroup.LayoutParams.MATCH_PARENT);
        railLp.rightMargin = dp(8);
        branchRow.addView(rail, railLp);

        LinearLayout branchCol = new LinearLayout(this);
        branchCol.setOrientation(LinearLayout.VERTICAL);

        final String chatId = r.optString("chat_id", "");
        final String rootChatId = r.optString("root_chat_id", chatId);
        final String cardId = "regia:" + rootChatId;
        final String name = r.optString("name", "Regia");
        final String folder = r.optString("folder_basename", "workspace");
        final String pauseReason = r.optString("pause_reason", "");
        final boolean paused = r.optBoolean("paused", false);
        final boolean waitingHuman = r.optBoolean("waiting_human", false);
        final String status = r.optString("status", "ACTIVE");
        final JSONObject mem = r.optJSONObject("memory");
        final String workersLabel = r.optString("workers_label", "");
        final String voice = r.optString("voice", "");
        boolean selected = cardId.equals(selectedCardId);

        LinearLayout regiaCard = new LinearLayout(this);
        regiaCard.setOrientation(LinearLayout.VERTICAL);
        regiaCard.setPadding(dp(12), dp(11), dp(12), dp(11));
        regiaCard.setBackground(roundedBox(
                selected ? colorCardSelected() : colorCard(),
                selected ? colorBorderActive() : (paused ? colorAmber() : colorBorder()),
                12,
                1));

        LinearLayout topRow = new LinearLayout(this);
        topRow.setOrientation(LinearLayout.HORIZONTAL);
        topRow.setGravity(Gravity.CENTER_VERTICAL);

        int dotColor = resolveStatusDotColor(paused, waitingHuman, status, mem);
        View dot = new View(this);
        dot.setBackground(circleDot(dotColor));
        LinearLayout.LayoutParams dotLp = new LinearLayout.LayoutParams(dp(9), dp(9));
        dotLp.rightMargin = dp(8);
        topRow.addView(dot, dotLp);

        TextView nameTv = new TextView(this);
        nameTv.setText(name);
        nameTv.setTextColor(colorText());
        nameTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        nameTv.setTypeface(Typeface.DEFAULT_BOLD);
        topRow.addView(nameTv, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        String badgeLabel = paused ? "IN PAUSA" : (waitingHuman ? "ATTESA" : "ATTIVA");
        int badgeColor = paused ? colorAmber() : (waitingHuman ? colorAmber() : colorGreen());
        TextView badgeTv = new TextView(this);
        badgeTv.setText(badgeLabel);
        badgeTv.setTextColor(badgeColor);
        badgeTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 10);
        badgeTv.setTypeface(Typeface.DEFAULT_BOLD);
        badgeTv.setPadding(dp(7), dp(3), dp(7), dp(3));
        badgeTv.setBackground(roundedBox(colorCardChild(), badgeColor, 6, 1));
        topRow.addView(badgeTv);

        regiaCard.addView(topRow);

        String subLine = "Cartella: " + folder + (pauseReason.isEmpty() ? "" : " - " + pauseReason);
        TextView subTv = new TextView(this);
        subTv.setText(subLine);
        subTv.setTextColor(colorMuted());
        subTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        regiaCard.addView(subTv, blockParams(5, 0));

        regiaCard.addView(buildMemoryBar(mem), blockParams(8, 0));

        LinearLayout bottomRow = new LinearLayout(this);
        bottomRow.setOrientation(LinearLayout.HORIZONTAL);
        bottomRow.setGravity(Gravity.CENTER_VERTICAL);

        TextView workersTv = new TextView(this);
        workersTv.setText(workersLabel);
        workersTv.setTextColor(colorTextSoft());
        workersTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        bottomRow.addView(workersTv, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        if (!chatId.isEmpty()) {
            Button holdBtn = makeHoldButton(paused);
            holdBtn.setOnClickListener(v -> {
                vibrateMs(25);
                sendChatHold(chatId, !paused);
            });
            LinearLayout.LayoutParams hLp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT);
            hLp.leftMargin = dp(8);
            bottomRow.addView(holdBtn, hLp);
        }

        regiaCard.addView(bottomRow, blockParams(8, 0));
        regiaCard.setOnClickListener(v -> {
            vibrateMs(15);
            selectedCardId = cardId;
            speakText(name, voice, true);
            renderCurrentState(true);
        });

        branchCol.addView(regiaCard);

        JSONArray children = r.optJSONArray("children");
        if (children != null && children.length() > 0) {
            for (int cIdx = 0; cIdx < children.length(); cIdx++) {
                JSONObject child = children.optJSONObject(cIdx);
                if (child != null) {
                    branchCol.addView(buildChildRow(child), blockParams(8, 0));
                }
            }
        }

        branchRow.addView(branchCol, new LinearLayout.LayoutParams(
                0,
                ViewGroup.LayoutParams.WRAP_CONTENT,
                1f));
        return branchRow;
    }

    private LinearLayout buildChildRow(final JSONObject child) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setPadding(dp(4), 0, 0, 0);

        View rail = new View(this);
        rail.setBackgroundColor(Color.argb(120, 56, 189, 248));
        LinearLayout.LayoutParams railLp = new LinearLayout.LayoutParams(dp(2), ViewGroup.LayoutParams.MATCH_PARENT);
        railLp.rightMargin = dp(8);
        row.addView(rail, railLp);

        final String chatId = child.optString("chat_id", "");
        final String cardId = "child:" + chatId;
        final String title = child.optString("title", "Figlio");
        final String role = child.optString("role", "figlio");
        final String status = child.optString("status", "ACTIVE");
        final boolean paused = child.optBoolean("paused", false);
        final boolean waitingHuman = child.optBoolean("waiting_human", false);
        final String pauseReason = child.optString("pause_reason", "");
        final JSONObject mem = child.optJSONObject("memory");
        final String voice = child.optString("voice", "");
        boolean selected = cardId.equals(selectedCardId);

        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(11), dp(10), dp(11), dp(10));
        card.setBackground(roundedBox(
                selected ? colorCardSelected() : colorCardChild(),
                selected ? colorBorderActive() : colorBorder(),
                12,
                1));

        LinearLayout top = new LinearLayout(this);
        top.setOrientation(LinearLayout.HORIZONTAL);
        top.setGravity(Gravity.CENTER_VERTICAL);

        View dot = new View(this);
        dot.setBackground(circleDot(resolveStatusDotColor(paused, waitingHuman, status, mem)));
        LinearLayout.LayoutParams dotLp = new LinearLayout.LayoutParams(dp(8), dp(8));
        dotLp.rightMargin = dp(7);
        top.addView(dot, dotLp);

        TextView titleTv = new TextView(this);
        titleTv.setText(title);
        titleTv.setTextColor(colorText());
        titleTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        titleTv.setTypeface(Typeface.DEFAULT_BOLD);
        top.addView(titleTv, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        if (!chatId.isEmpty()) {
            Button holdBtn = makeHoldButton(paused);
            holdBtn.setOnClickListener(v -> {
                vibrateMs(25);
                sendChatHold(chatId, !paused);
            });
            top.addView(holdBtn);
        }

        card.addView(top);

        String stateWord = paused ? "In pausa" : (waitingHuman ? "Attesa conferma" : status);
        String subText = role + " - " + stateWord + (pauseReason.isEmpty() ? "" : " (" + pauseReason + ")");
        TextView subTv = new TextView(this);
        subTv.setText(subText);
        subTv.setTextColor(colorMuted());
        subTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        card.addView(subTv, blockParams(4, 0));

        card.addView(buildMemoryBar(mem), blockParams(6, 0));

        card.setOnClickListener(v -> {
            vibrateMs(15);
            selectedCardId = cardId;
            speakText(title, voice, true);
            renderCurrentState(true);
        });

        row.addView(card, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        return row;
    }

    private Button makeHoldButton(boolean currentlyPaused) {
        Button btn = new Button(this);
        btn.setText(currentlyPaused ? "Riprendi" : "Pausa");
        btn.setAllCaps(false);
        btn.setSingleLine(true);
        btn.setTextColor(colorText());
        btn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        btn.setTypeface(Typeface.DEFAULT_BOLD);
        btn.setMinWidth(0);
        btn.setMinimumWidth(0);
        btn.setMinHeight(dp(38));
        btn.setMinimumHeight(dp(38));
        btn.setPadding(dp(11), dp(4), dp(11), dp(4));
        btn.setEnabled(!actionInFlight);
        int bg = currentlyPaused ? Color.argb(50, 16, 185, 129) : Color.argb(36, 9, 132, 227);
        int border = currentlyPaused ? colorGreen() : colorBorder();
        btn.setBackground(roundedBox(bg, border, 8, 1));
        return btn;
    }

    private int resolveStatusDotColor(boolean paused, boolean waitingHuman, String status, JSONObject mem) {
        if ("BLOCKED".equalsIgnoreCase(status)) {
            return colorRed();
        }
        if (paused || waitingHuman) {
            return colorAmber();
        }
        String memColor = mem != null ? mem.optString("color", "green") : "green";
        if ("red".equalsIgnoreCase(memColor)) {
            return colorRed();
        }
        if ("amber".equalsIgnoreCase(memColor)) {
            return colorAmber();
        }
        return colorGreen();
    }

    private LinearLayout buildMemoryBar(JSONObject mem) {
        double pct = mem != null ? mem.optDouble("pct", 0.0) : 0.0;
        float clampedPct = (float) Math.max(0.0, Math.min(100.0, pct));
        String memText = mem != null ? mem.optString("text", "0%") : "0%";
        String memColorName = mem != null ? mem.optString("color", "green") : "green";

        int fillColor;
        if ("red".equalsIgnoreCase(memColorName) || clampedPct > 85f) {
            fillColor = colorRed();
        } else if ("amber".equalsIgnoreCase(memColorName) || clampedPct >= 60f) {
            fillColor = colorAmber();
        } else {
            fillColor = colorGreen();
        }

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);

        LinearLayout track = new LinearLayout(this);
        track.setOrientation(LinearLayout.HORIZONTAL);
        track.setWeightSum(100f);
        track.setBackground(roundedBox(Color.argb(50, 148, 163, 184), 0, 4, 0));

        View fill = new View(this);
        fill.setBackground(roundedBox(fillColor, 0, 4, 0));
        track.addView(fill, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, clampedPct));

        View remain = new View(this);
        track.addView(remain, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 100f - clampedPct));

        LinearLayout.LayoutParams trackLp = new LinearLayout.LayoutParams(0, dp(7), 1f);
        row.addView(track, trackLp);

        TextView pctTv = new TextView(this);
        pctTv.setText(memText);
        pctTv.setTextColor(colorMuted());
        pctTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        pctTv.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams lblLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        lblLp.leftMargin = dp(8);
        row.addView(pctTv, lblLp);

        return row;
    }

    private LinearLayout buildConvoyCard(final JSONObject conv) {
        final String convId = "convoy:" + conv.optString("convoy_id", "");
        final String title = conv.optString("title", "Pacco Tracciato");
        final String step = conv.optString("step", "");
        final String voice = conv.optString("voice", step);
        boolean selected = convId.equals(selectedCardId);

        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(12), dp(10), dp(12), dp(10));
        card.setBackground(roundedBox(
                selected ? colorCardSelected() : colorCard(),
                selected ? colorBorderActive() : colorBorder(),
                12,
                1));

        TextView tTv = new TextView(this);
        tTv.setText(title);
        tTv.setTextColor(colorText());
        tTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        tTv.setTypeface(Typeface.DEFAULT_BOLD);
        card.addView(tTv);

        TextView sTv = new TextView(this);
        sTv.setText(step);
        sTv.setTextColor(colorMuted());
        sTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        card.addView(sTv, blockParams(3, 0));

        card.setOnClickListener(v -> {
            vibrateMs(15);
            selectedCardId = convId;
            speakText(title, voice, true);
            renderCurrentState(true);
        });
        return card;
    }

    private LinearLayout buildGatesAndCustomsSection(final JSONObject entity) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);

        final String entityId = entity.optString("entity_id", "");
        JSONArray gates = entity.optJSONArray("gates_list");
        if (gates != null && gates.length() > 0) {
            for (int i = 0; i < gates.length(); i++) {
                final JSONObject g = gates.optJSONObject(i);
                if (g == null) {
                    continue;
                }
                final String gKey = g.optString("key", "");
                final String cardId = "gate:" + gKey;
                final String gTitle = g.optString("title", gKey);
                final boolean locked = g.optBoolean("locked", true);
                final boolean editable = g.optBoolean("editable", true);
                final String gSub = locked ? g.optString("sub_locked", "") : g.optString("sub_unlocked", "");
                final String gVoice = locked ? g.optString("voice_locked", "") : g.optString("voice_unlocked", "");
                boolean selected = cardId.equals(selectedCardId);

                LinearLayout card = new LinearLayout(this);
                card.setOrientation(LinearLayout.VERTICAL);
                card.setPadding(dp(12), dp(11), dp(12), dp(11));
                card.setBackground(roundedBox(
                        selected ? colorCardSelected() : colorCard(),
                        selected ? colorBorderActive() : colorBorder(),
                        12,
                        1));

                LinearLayout top = new LinearLayout(this);
                top.setOrientation(LinearLayout.HORIZONTAL);
                top.setGravity(Gravity.CENTER_VERTICAL);

                TextView tTv = new TextView(this);
                tTv.setText(gTitle);
                tTv.setTextColor(colorText());
                tTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
                tTv.setTypeface(Typeface.DEFAULT_BOLD);
                top.addView(tTv, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

                Button gateBtn = new Button(this);
                gateBtn.setText(locked ? "Sblocca" : "Blocca");
                gateBtn.setAllCaps(false);
                gateBtn.setSingleLine(true);
                gateBtn.setTextColor(editable ? colorText() : colorMuted());
                gateBtn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
                gateBtn.setTypeface(Typeface.DEFAULT_BOLD);
                gateBtn.setMinWidth(0);
                gateBtn.setMinimumWidth(0);
                gateBtn.setMinHeight(dp(38));
                gateBtn.setMinimumHeight(dp(38));
                gateBtn.setPadding(dp(11), dp(4), dp(11), dp(4));
                gateBtn.setEnabled(editable && !actionInFlight);
                gateBtn.setAlpha(editable ? 1.0f : 0.45f);
                int gBg = locked ? Color.argb(44, 245, 158, 11) : Color.argb(44, 16, 185, 129);
                int gBorder = locked ? colorAmber() : colorGreen();
                gateBtn.setBackground(roundedBox(gBg, gBorder, 8, 1));
                gateBtn.setOnClickListener(v -> {
                    vibrateMs(25);
                    sendToggleGate(entityId, gKey);
                });
                top.addView(gateBtn);

                card.addView(top);

                TextView subTv = new TextView(this);
                subTv.setText((locked ? "Bloccato: " : "Autorizzato: ") + gSub);
                subTv.setTextColor(colorMuted());
                subTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
                card.addView(subTv, blockParams(5, 0));

                card.setOnClickListener(v -> {
                    vibrateMs(15);
                    selectedCardId = cardId;
                    speakText(gTitle, gVoice, true);
                    renderCurrentState(true);
                });

                box.addView(card, blockParams(0, 8));
            }
        }

        JSONObject customs = entity.optJSONObject("customs");
        if (customs != null) {
            final String customsCardId = "customs:" + entityId;
            final String status = customs.optString("status", "ok");
            final String title = customs.optString("title", "Dogana Multi-Cartella");
            final String sub = customs.optString("sub", "");
            final String voice = customs.optString("voice", sub);
            boolean warn = "warn".equalsIgnoreCase(status);
            boolean selected = customsCardId.equals(selectedCardId);

            LinearLayout cCard = new LinearLayout(this);
            cCard.setOrientation(LinearLayout.VERTICAL);
            cCard.setPadding(dp(12), dp(11), dp(12), dp(11));
            cCard.setBackground(roundedBox(
                    selected ? colorCardSelected() : colorCard(),
                    selected ? colorBorderActive() : (warn ? colorAmber() : colorGreen()),
                    12,
                    1));

            LinearLayout top = new LinearLayout(this);
            top.setOrientation(LinearLayout.HORIZONTAL);
            top.setGravity(Gravity.CENTER_VERTICAL);

            View dot = new View(this);
            dot.setBackground(circleDot(warn ? colorAmber() : colorGreen()));
            LinearLayout.LayoutParams dotLp = new LinearLayout.LayoutParams(dp(9), dp(9));
            dotLp.rightMargin = dp(8);
            top.addView(dot, dotLp);

            TextView tTv = new TextView(this);
            tTv.setText(title);
            tTv.setTextColor(colorText());
            tTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
            tTv.setTypeface(Typeface.DEFAULT_BOLD);
            top.addView(tTv, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

            cCard.addView(top);

            TextView subTv = new TextView(this);
            subTv.setText(sub);
            subTv.setTextColor(colorMuted());
            subTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
            cCard.addView(subTv, blockParams(5, 0));

            cCard.setOnClickListener(v -> {
                vibrateMs(15);
                selectedCardId = customsCardId;
                speakText(title, voice, true);
                renderCurrentState(true);
            });

            box.addView(cCard, blockParams(0, 8));
        }

        return box;
    }

    private LinearLayout buildEmptyStateCard() {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(14), dp(14), dp(14), dp(14));
        card.setBackground(roundedBox(colorCard(), colorBorder(), 12, 1));

        TextView t = new TextView(this);
        t.setText("Nessuna Regia o Entita attiva");
        t.setTextColor(colorText());
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        card.addView(t);

        TextView s = new TextView(this);
        s.setText("Avvia God Mode in una conversazione sul Mac: le Regie attive compariranno qui automaticamente.");
        s.setTextColor(colorMuted());
        s.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        card.addView(s, blockParams(5, 0));

        return card;
    }

    private TextView makeSectionLabel(String text) {
        TextView tv = new TextView(this);
        tv.setText(text.toUpperCase(Locale.ITALIAN));
        tv.setTextColor(colorMuted());
        tv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        return tv;
    }

    private void renderPinView() {
        pinScroll.removeAllViews();
        pinScroll.setBackgroundColor(colorBg());

        boolean landscape = isLandscapeOrientation();

        LinearLayout outer = new LinearLayout(this);
        outer.setOrientation(LinearLayout.VERTICAL);
        outer.setGravity(Gravity.CENTER);
        outer.setPadding(dp(landscape ? 16 : 20), dp(landscape ? 10 : 24), dp(landscape ? 16 : 20), dp(landscape ? 10 : 24));

        LinearLayout card = new LinearLayout(this);
        card.setOrientation(landscape ? LinearLayout.HORIZONTAL : LinearLayout.VERTICAL);
        card.setGravity(landscape ? Gravity.CENTER_VERTICAL : Gravity.CENTER_HORIZONTAL);
        card.setPadding(dp(landscape ? 16 : 18), dp(landscape ? 14 : 20), dp(landscape ? 16 : 18), dp(landscape ? 14 : 20));
        card.setBackground(roundedBox(colorCard(), colorBorder(), 14, 1));

        LinearLayout infoCol = new LinearLayout(this);
        infoCol.setOrientation(LinearLayout.VERTICAL);
        infoCol.setGravity(Gravity.CENTER_HORIZONTAL);

        TextView title = new TextView(this);
        title.setText("Sblocco Company Director");
        title.setTextColor(colorText());
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, landscape ? 16 : 17);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setGravity(Gravity.CENTER);
        infoCol.addView(title);

        TextView sub = new TextView(this);
        sub.setText("Inserisci il PIN a 6 cifre mostrato sul Mac");
        sub.setTextColor(colorMuted());
        sub.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        sub.setGravity(Gravity.CENTER);
        infoCol.addView(sub, blockParams(4, landscape ? 10 : 14));

        LinearLayout dotsRow = new LinearLayout(this);
        dotsRow.setOrientation(LinearLayout.HORIZONTAL);
        dotsRow.setGravity(Gravity.CENTER);
        dotsRow.setPadding(dp(10), dp(landscape ? 8 : 12), dp(10), dp(landscape ? 8 : 12));
        dotsRow.setBackground(roundedBox(colorCardChild(), colorBorder(), 10, 1));
        for (int i = 0; i < 6; i++) {
            boolean filled = i < pinBuffer.length();
            TextView slot = new TextView(this);
            slot.setText(filled ? String.valueOf(pinBuffer.charAt(i)) : "-");
            slot.setTextColor(filled ? Color.parseColor("#38BDF8") : colorMuted());
            slot.setTextSize(TypedValue.COMPLEX_UNIT_SP, landscape ? 18 : 20);
            slot.setTypeface(Typeface.DEFAULT_BOLD);
            slot.setGravity(Gravity.CENTER);
            LinearLayout.LayoutParams sLp = new LinearLayout.LayoutParams(dp(landscape ? 28 : 34), dp(landscape ? 28 : 34));
            if (i > 0) {
                sLp.leftMargin = dp(landscape ? 4 : 6);
            }
            dotsRow.addView(slot, sLp);
        }
        infoCol.addView(dotsRow, blockParams(0, 6));

        TextView errTv = new TextView(this);
        errTv.setText(pinError);
        errTv.setTextColor(colorRed());
        errTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        errTv.setGravity(Gravity.CENTER);
        errTv.setMinHeight(dp(18));
        infoCol.addView(errTv, blockParams(2, landscape ? 0 : 10));

        LinearLayout keypadCol = new LinearLayout(this);
        keypadCol.setOrientation(LinearLayout.VERTICAL);

        String[][] grid = {
            {"1", "2", "3"},
            {"4", "5", "6"},
            {"7", "8", "9"},
            {"Cancella", "0", "Entra"},
        };

        for (int rIdx = 0; rIdx < grid.length; rIdx++) {
            String[] rowLabels = grid[rIdx];
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            for (int c = 0; c < rowLabels.length; c++) {
                final String key = rowLabels[c];
                Button btn = new Button(this);
                btn.setText(key);
                btn.setAllCaps(false);
                btn.setSingleLine(true);
                btn.setMinWidth(0);
                btn.setMinimumWidth(0);
                int btnH = dp(landscape ? 42 : 50);
                btn.setMinHeight(btnH);
                btn.setMinimumHeight(btnH);
                btn.setEnabled(!authSubmitting);

                if ("Entra".equals(key)) {
                    btn.setTextColor(Color.parseColor("#FFFFFF"));
                    btn.setTextSize(TypedValue.COMPLEX_UNIT_SP, landscape ? 13 : 14);
                    btn.setTypeface(Typeface.DEFAULT_BOLD);
                    btn.setBackground(roundedBox(colorAccent(), colorBorderActive(), 10, 1));
                    btn.setOnClickListener(v -> {
                        vibrateMs(25);
                        if (!pinBuffer.isEmpty()) {
                            submitPin(pinBuffer, false);
                        }
                    });
                } else if ("Cancella".equals(key)) {
                    btn.setTextColor(colorMuted());
                    btn.setTextSize(TypedValue.COMPLEX_UNIT_SP, landscape ? 12 : 13);
                    btn.setTypeface(Typeface.DEFAULT_BOLD);
                    btn.setBackground(roundedBox(colorCardChild(), colorBorder(), 10, 1));
                    btn.setOnClickListener(v -> {
                        vibrateMs(15);
                        pinBuffer = "";
                        pinError = "";
                        renderPinView();
                    });
                } else {
                    btn.setTextColor(colorText());
                    btn.setTextSize(TypedValue.COMPLEX_UNIT_SP, landscape ? 16 : 18);
                    btn.setTypeface(Typeface.DEFAULT_BOLD);
                    btn.setBackground(roundedBox(colorCardChild(), colorBorder(), 10, 1));
                    btn.setOnClickListener(v -> {
                        if (pinBuffer.length() >= 6) {
                            return;
                        }
                        vibrateMs(15);
                        pinBuffer = pinBuffer + key;
                        pinError = "";
                        if (pinBuffer.length() == 6) {
                            renderPinView();
                            submitPin(pinBuffer, false);
                        } else {
                            renderPinView();
                        }
                    });
                }

                LinearLayout.LayoutParams kLp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
                if (c > 0) {
                    kLp.leftMargin = dp(landscape ? 6 : 8);
                }
                row.addView(btn, kLp);
            }
            int rowBottom = (rIdx == grid.length - 1) ? 0 : (landscape ? 6 : 8);
            keypadCol.addView(row, blockParams(0, rowBottom));
        }

        if (landscape) {
            LinearLayout.LayoutParams infoLp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 0.44f);
            infoLp.rightMargin = dp(16);
            card.addView(infoCol, infoLp);
            card.addView(keypadCol, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 0.56f));
        } else {
            card.addView(infoCol, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
            card.addView(keypadCol, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        }

        LinearLayout.LayoutParams cardLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        outer.addView(card, cardLp);
        pinScroll.addView(outer, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));
    }

    private void renderReconnectView() {
        reconnectScroll.removeAllViews();
        reconnectScroll.setBackgroundColor(colorBg());

        LinearLayout outer = new LinearLayout(this);
        outer.setOrientation(LinearLayout.VERTICAL);
        outer.setGravity(Gravity.CENTER);
        outer.setPadding(dp(20), dp(24), dp(20), dp(24));

        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setGravity(Gravity.CENTER_HORIZONTAL);
        card.setPadding(dp(20), dp(22), dp(20), dp(22));
        card.setBackground(roundedBox(colorCard(), colorBorderActive(), 14, 1));

        TextView title = new TextView(this);
        title.setText("Connessione al Mac in attesa");
        title.setTextColor(Color.parseColor("#38BDF8"));
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 18);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setGravity(Gravity.CENTER);
        card.addView(title);

        TextView desc = new TextView(this);
        desc.setText("Verifica il cavo USB, adb reverse sulla porta 4517 e il server locale attivo sul Mac. Nuovo tentativo automatico tra 3 secondi.");
        desc.setTextColor(colorTextSoft());
        desc.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        desc.setGravity(Gravity.CENTER);
        card.addView(desc, blockParams(8, lastConnectError.isEmpty() ? 16 : 8));

        if (!lastConnectError.isEmpty()) {
            TextView diagTv = new TextView(this);
            diagTv.setText(lastConnectError);
            diagTv.setTextColor(colorMuted());
            diagTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
            diagTv.setGravity(Gravity.CENTER);
            card.addView(diagTv, blockParams(0, 14));
        }

        Button retryBtn = new Button(this);
        retryBtn.setText("Riprova ora");
        retryBtn.setAllCaps(false);
        retryBtn.setTextColor(Color.parseColor("#FFFFFF"));
        retryBtn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        retryBtn.setTypeface(Typeface.DEFAULT_BOLD);
        retryBtn.setMinHeight(dp(48));
        retryBtn.setMinimumHeight(dp(48));
        retryBtn.setBackground(roundedBox(colorAccent(), colorBorderActive(), 10, 1));
        retryBtn.setOnClickListener(v -> {
            vibrateMs(25);
            attemptConnectOrAuth();
        });
        card.addView(retryBtn, blockParams(0, 0));

        outer.addView(card, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));
        reconnectScroll.addView(outer, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));
    }
}
