// SPDX-License-Identifier: AGPL-3.0-only
package io.penlink.app;

import android.app.Activity;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

import java.io.File;
import java.io.FileOutputStream;
import android.os.Bundle;
import android.util.Log;
import android.view.Gravity;
import android.view.InputDevice;
import android.view.MotionEvent;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.TextView;

/** Pantalla completa: video decodificado + captura directa del lapiz. */
public class MainActivity extends Activity implements VideoClient.Callback,
        PenClient.Callback {
    private static final String TAG = "PenLink";

    private FrameLayout root;
    private AspectSurfaceView surface;
    private TextView status;
    private VideoClient video;
    private PenClient pen;
    private volatile boolean firstFrame;
    private volatile boolean blackMode;
    private boolean resumed;
    private long lastDebug;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        requestWindowFeature(Window.FEATURE_NO_TITLE);

        root = new FrameLayout(this);
        root.setBackgroundColor(0xFF000000);
        root.setFocusable(true);
        root.setFocusableInTouchMode(true);

        surface = new AspectSurfaceView(this);
        FrameLayout.LayoutParams surfaceParams = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT,
                FrameLayout.LayoutParams.WRAP_CONTENT, Gravity.CENTER);
        root.addView(surface, surfaceParams);

        status = new TextView(this);
        status.setTextColor(0xFFE6EDF3);
        status.setTextSize(16f);
        status.setGravity(Gravity.CENTER);
        status.setBackgroundColor(0x66000000);
        status.setPadding(28, 18, 28, 18);
        status.setText("Buscando PenLink en el ordenador...");
        status.setVisibility(View.GONE);
        FrameLayout.LayoutParams statusParams = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT,
                FrameLayout.LayoutParams.WRAP_CONTENT, Gravity.CENTER);
        root.addView(status, statusParams);
        setContentView(root);

        surface.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) ->
                updateViewport());

        video = new VideoClient(surface, this);
        PenClient.setDebugDir(getExternalFilesDir(null));
        pen = new PenClient(this);
        root.requestFocus();
        // Entrega cada muestra del lapiz sin esperar al vsync (idea de foldpen).
        if (Build.VERSION.SDK_INT >= 32) {
            root.requestUnbufferedDispatch(InputDevice.SOURCE_CLASS_POINTER);
        }
        hideSystemUi();
    }

    @Override
    protected void onResume() {
        super.onResume();
        resumed = true;
        video.start();
        pen.start();
        hideSystemUi();
        updateViewport();
    }

    @Override
    protected void onPause() {
        // No cerramos los sockets aqui: Huawei alterna onPause/onResume con
        // cada cambio de orientacion y eso cortaba el espejo y el lapiz.
        resumed = false;
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        video.stop();
        pen.stop();
        super.onDestroy();
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) {
            hideSystemUi();
        }
    }

    private void hideSystemUi() {
        Window window = getWindow();
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController controller = window.getInsetsController();
            if (controller != null) {
                controller.hide(WindowInsets.Type.systemBars());
                controller.setSystemBarsBehavior(
                        WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            }
        } else {
            window.getDecorView().setSystemUiVisibility(
                    View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                            | View.SYSTEM_UI_FLAG_FULLSCREEN
                            | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                            | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                            | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                            | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
        }
        window.addFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN);
    }

    private void updateViewport() {
        int sw = root.getWidth();
        int sh = root.getHeight();
        if (sw <= 0 || sh <= 0) {
            return;
        }
        float rx, ry, rw, rh;
        if (blackMode) {
            // Sin imagen: toda la pantalla de la tablet equivale al monitor.
            rx = 0f;
            ry = 0f;
            rw = 1f;
            rh = 1f;
        } else {
            rx = surface.getX() / sw;
            ry = surface.getY() / sh;
            rw = surface.getWidth() / (float) sw;
            rh = surface.getHeight() / (float) sh;
        }
        pen.setViewport(sw, sh, rx, ry, rw, rh);
    }

    @Override
    public void onMode(String newMode) {
        final boolean black = "black".equals(newMode);
        runOnUiThread(() -> {
            blackMode = black;
            surface.setVisibility(black ? View.GONE : View.VISIBLE);
            if (black) {
                status.setVisibility(View.GONE);
            }
            updateViewport();
        });
    }

    // --------------------------------------------------------------- video callbacks
    @Override
    public void onVideoSize(int width, int height) {
        runOnUiThread(() -> {
            surface.setVideoSize(width, height);
            updateViewport();
        });
    }

    @Override
    public void onFirstFrame() {
        firstFrame = true;
        runOnUiThread(() -> status.setVisibility(View.GONE));
    }

    @Override
    public void onStatus(String text) {
        // La imagen ya se ve bien; no mostramos carteles que la tapen.
        // Los errores siguen en logcat y en el log del daemon.
    }

    // ---------------------------------------------------------------- pen callbacks
    @Override
    public void onConnected(boolean connected) {
        Log.i(TAG, "lapiz " + (connected ? "conectado" : "desconectado"));
    }

    // -------------------------------------------------------------------- stylus
    @Override
    public boolean dispatchTouchEvent(MotionEvent event) {
        if (handleStylus(event)) {
            return true;
        }
        return super.dispatchTouchEvent(event);
    }

    @Override
    public boolean dispatchGenericMotionEvent(MotionEvent event) {
        if (handleStylus(event)) {
            return true;
        }
        return super.dispatchGenericMotionEvent(event);
    }

    private void debugEvent(MotionEvent event) {
        long now = SystemClock.uptimeMillis();
        if (now - lastDebug < 150) {
            return;
        }
        lastDebug = now;
        try {
            File dir = getExternalFilesDir(null);
            if (dir == null) {
                return;
            }
            String line = System.currentTimeMillis()
                    + " action=" + event.getActionMasked()
                    + " tool=" + event.getToolType(0)
                    + " src=" + event.getSource()
                    + " fingers=" + event.getPointerCount()
                    + " p=" + String.format("%.3f", event.getPressure(0))
                    + " x=" + event.getX(0)
                    + " y=" + event.getY(0)
                    + " black=" + blackMode + "\n";
            FileOutputStream out = new FileOutputStream(new File(dir, "events.log"), true);
            out.write(line.getBytes("UTF-8"));
            out.close();
        } catch (Exception ignored) {
        }
    }

    private boolean handleStylus(MotionEvent event) {
        if (event.getPointerCount() < 1) {
            return false;
        }
        debugEvent(event);
        int toolType = event.getToolType(0);
        if (toolType != MotionEvent.TOOL_TYPE_STYLUS
                && toolType != MotionEvent.TOOL_TYPE_ERASER) {
            return false;
        }
        int action = event.getActionMasked();
        int type;
        boolean history = false;
        if (action == MotionEvent.ACTION_DOWN) {
            type = Protocol.TYPE_DOWN;
        } else if (action == MotionEvent.ACTION_MOVE) {
            type = event.getPressure(0) > 0f ? Protocol.TYPE_DOWN : Protocol.TYPE_HOVER;
            history = true;
        } else if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
            type = Protocol.TYPE_UP;
        } else if (action == MotionEvent.ACTION_HOVER_ENTER
                || action == MotionEvent.ACTION_HOVER_MOVE) {
            type = Protocol.TYPE_HOVER;
            history = true;
        } else if (action == MotionEvent.ACTION_HOVER_EXIT) {
            // Android manda HOVER_EXIT justo antes de cada DOWN. Retardamos la
            // salida de proximidad para no perder el primer punto del trazo.
            handler.removeCallbacks(proximityOut);
            handler.postDelayed(proximityOut, 150);
            return true;
        } else {
            return false;
        }

        // Un DOWN o un hover nuevo cancelan una salida de proximidad pendiente.
        handler.removeCallbacks(proximityOut);
        if (history && type == Protocol.TYPE_HOVER) {
            handler.postDelayed(proximityOut, 400);
        }

        int tool = toolType == MotionEvent.TOOL_TYPE_ERASER
                ? Protocol.TOOL_ERASER : Protocol.TOOL_PEN;
        int buttons = event.getButtonState();
        if (history) {
            for (int k = 0; k < event.getHistorySize(); k++) {
                sendSample(event, tool, buttons, type, true, k);
            }
        }
        sendSample(event, tool, buttons, type, false, 0);
        return true;
    }

    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable proximityOut = () -> pen.send(
            Protocol.TYPE_LEAVE, Protocol.TOOL_PEN, 0,
            0f, 0f, 0f, 0f, 0f, 0f);

    private void sendSample(MotionEvent event, int tool, int buttons,
                            int type, boolean historical, int k) {
        float x = historical ? event.getHistoricalX(0, k) : event.getX(0);
        float y = historical ? event.getHistoricalY(0, k) : event.getY(0);
        float u;
        float v;
        if (blackMode) {
            u = x / Math.max(1, root.getWidth());
            v = y / Math.max(1, root.getHeight());
        } else {
            u = (x - surface.getX()) / Math.max(1, surface.getWidth());
            v = (y - surface.getY()) / Math.max(1, surface.getHeight());
        }
        float pressure = 0f;
        float tiltX = 0f;
        float tiltY = 0f;
        float orientation = 0f;
        if (type != Protocol.TYPE_UP) {
            pressure = historical ? event.getHistoricalPressure(0, k)
                                  : event.getPressure(0);
            try {
                float tilt = historical
                        ? event.getHistoricalAxisValue(MotionEvent.AXIS_TILT, 0, k)
                        : event.getAxisValue(MotionEvent.AXIS_TILT);
                float angle = historical
                        ? event.getHistoricalAxisValue(MotionEvent.AXIS_ORIENTATION, 0, k)
                        : event.getAxisValue(MotionEvent.AXIS_ORIENTATION);
                orientation = angle;
                tiltX = (float) Math.toDegrees(tilt * Math.cos(angle));
                tiltY = (float) Math.toDegrees(tilt * Math.sin(angle));
            } catch (Exception ignored) {
            }
        }
        pen.send(type, tool, buttons, u, v, pressure, tiltX, tiltY, orientation);
    }
}
