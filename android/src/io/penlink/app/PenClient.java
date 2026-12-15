// SPDX-License-Identifier: AGPL-3.0-only
package io.penlink.app;

import android.os.Build;
import android.os.SystemClock;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.DataOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.Socket;
import java.net.SocketTimeoutException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;

/** Envia los eventos del lapiz al daemon por un socket local (baja latencia). */
public class PenClient implements Runnable {
    private static final String TAG = "PenLinkPen";
    private static volatile File debugDir;

    static void setDebugDir(File dir) {
        debugDir = dir;
    }

    private void dbg(String line) {
        try {
            if (debugDir == null) {
                return;
            }
            FileOutputStream out = new FileOutputStream(
                    new File(debugDir, "events.log"), true);
            out.write((System.currentTimeMillis() + " PEN " + line + "\n")
                    .getBytes("UTF-8"));
            out.close();
        } catch (Exception ignored) {
        }
    }

    public interface Callback {
        void onConnected(boolean connected);

        void onStatus(String text);
    }

    private final Callback callback;
    private volatile boolean running;
    private volatile DataOutputStream out;
    private volatile Socket socket;
    private Thread thread;
    private final Object writeLock = new Object();
    private final LinkedBlockingQueue<byte[]> pending = new LinkedBlockingQueue<>(1024);
    private Thread writer;
    private volatile int screenWidth = 2560;
    private volatile int screenHeight = 1600;
    private volatile float rectX;
    private volatile float rectY;
    private volatile float rectW = 1f;
    private volatile float rectH = 1f;
    private long sent;

    public PenClient(Callback callback) {
        this.callback = callback;
    }

    public void start() {
        if (running) {
            return;
        }
        running = true;
        writer = new Thread(this::writeLoop, "penlink-pen-writer");
        writer.setPriority(Thread.MAX_PRIORITY);
        writer.start();
        thread = new Thread(this, "penlink-pen");
        thread.setPriority(Thread.MAX_PRIORITY);
        thread.start();
    }

    /** El socket se escribe fuera del hilo principal (MotionEvent llega ahi). */
    private void writeLoop() {
        while (running) {
            byte[] packet;
            try {
                packet = pending.poll(200, TimeUnit.MILLISECONDS);
            } catch (InterruptedException ignored) {
                break;
            }
            if (packet == null) {
                continue;
            }
            DataOutputStream stream = out;
            if (stream == null) {
                pending.clear();
                continue;
            }
            try {
                synchronized (writeLock) {
                    if (out != null) {
                        out.write(packet);
                    }
                }
                sent++;
                if (sent % 20 == 0) {
                    dbg("sent=" + sent);
                }
            } catch (Exception exc) {
                dbg("send error " + exc);
                close();
                pending.clear();
            }
        }
    }

    public void stop() {
        running = false;
        close();
        pending.clear();
        if (thread != null) {
            try {
                thread.join(1500);
            } catch (InterruptedException ignored) {
            }
            thread = null;
        }
        if (writer != null) {
            try {
                writer.join(1500);
            } catch (InterruptedException ignored) {
            }
            writer = null;
        }
    }

    public void setViewport(int screenW, int screenH,
                            float rx, float ry, float rw, float rh) {
        screenWidth = screenW;
        screenHeight = screenH;
        rectX = rx;
        rectY = ry;
        rectW = rw;
        rectH = rh;
    }

    @Override
    public void run() {
        while (running) {
            try {
                Socket sock = Protocol.connect(Protocol.INPUT_PORT);
                sock.setSoTimeout(6000);
                final InputStream reader = sock.getInputStream();
                DataOutputStream stream = new DataOutputStream(sock.getOutputStream());
                JSONObject hello = new JSONObject();
                hello.put("t", "hello");
                hello.put("w", screenWidth);
                hello.put("h", screenHeight);
                hello.put("model", Build.MANUFACTURER + " " + Build.MODEL);
                JSONArray rect = new JSONArray();
                rect.put(rectX);
                rect.put(rectY);
                rect.put(rectW);
                rect.put(rectH);
                hello.put("rect", rect);
                byte[] payload = hello.toString().getBytes("UTF-8");
                stream.writeInt(payload.length);
                stream.write(payload);
                stream.flush();
                synchronized (writeLock) {
                    socket = sock;
                    out = stream;
                }
                callback.onConnected(true);
                callback.onStatus("");
                dbg("connect ok");
                Log.i(TAG, "lapiz conectado");
                // El servidor envia un byte cada 2s: si no llega nada o se
                //cierra la conexion, volvemos a conectar.
                while (running) {
                    try {
                        if (reader.read() < 0) {
                            break;
                        }
                    } catch (SocketTimeoutException timeout) {
                        continue;
                    }
                }
            } catch (Exception exc) {
                if (running) {
                    dbg("error " + exc);
                    Log.w(TAG, "lapiz sin conexion: " + exc);
                }
            } finally {
                close();
                dbg("closed");
                callback.onConnected(false);
            }
            if (running) {
                try {
                    Thread.sleep(800);
                } catch (InterruptedException ignored) {
                }
            }
        }
    }

    public void send(int type, int tool, int buttons, float x, float y,
                     float pressure, float tiltX, float tiltY, float orientation) {
        DataOutputStream stream = out;
        if (stream == null) {
            return;
        }
        byte[] packet = new byte[32];
        ByteBuffer buffer = ByteBuffer.wrap(packet).order(ByteOrder.LITTLE_ENDIAN);
        buffer.put((byte) type);
        buffer.put((byte) tool);
        buffer.putShort((short) buttons);
        buffer.putFloat(clamp01(x));
        buffer.putFloat(clamp01(y));
        buffer.putFloat(Math.max(0f, Math.min(1f, pressure)));
        buffer.putFloat(clampTilt(tiltX));
        buffer.putFloat(clampTilt(tiltY));
        buffer.putFloat(orientation);
        buffer.putInt((int) (SystemClock.uptimeMillis() & 0xffffffffL));
        if (!pending.offer(packet)) {
            // Cola llena: descartamos la muestra mas vieja para no atrasar.
            pending.poll();
            pending.offer(packet);
        }
    }

    public long sentCount() {
        return sent;
    }

    private static float clamp01(float value) {
        if (value < 0f) {
            return 0f;
        }
        return Math.min(value, 1f);
    }

    private static float clampTilt(float value) {
        if (value < -89f) {
            return -89f;
        }
        return Math.min(value, 89f);
    }

    private void close() {
        synchronized (writeLock) {
            Socket sock = socket;
            socket = null;
            out = null;
            if (sock != null) {
                try {
                    sock.close();
                } catch (Exception ignored) {
                }
            }
        }
    }
}
