// SPDX-License-Identifier: AGPL-3.0-only
package io.penlink.app;

import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaCodecList;
import android.media.MediaFormat;
import android.os.Build;
import android.os.SystemClock;
import android.util.Base64;
import android.util.Log;
import android.view.Surface;
import android.view.SurfaceHolder;

import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.EOFException;
import java.net.Socket;
import java.net.SocketTimeoutException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.ByteOrder;

/** Recibe H.264 por TCP, lo decodifica con MediaCodec y lo pinta a pantalla completa. */
public class VideoClient implements Runnable, SurfaceHolder.Callback {
    private static final String TAG = "PenLinkVideo";
    private static final int MAX_FRAME = 8 * 1024 * 1024;

    public interface Callback {
        void onVideoSize(int width, int height);

        void onFirstFrame();

        void onStatus(String text);

        void onMode(String mode);
    }

    /** Cambio de modo pedido por el ordenador: reconectamos sin mostrar error. */
    private static class ModeChange extends Exception {
        ModeChange() {
            super("mode-change");
        }
    }

    private final AspectSurfaceView view;
    private final Callback callback;
    private volatile boolean running;
    private volatile Surface surface;
    private volatile int generation;
    private Thread thread;
    private Socket socket;
    private MediaCodec codec;
    private int width = 1920;
    private int height = 1080;
    private volatile boolean firstFrame;
    private volatile String mode = "mirror";
    private volatile long currentSeq;
    private volatile String drainError;
    private long dropped;

    public VideoClient(AspectSurfaceView view, Callback callback) {
        this.view = view;
        this.callback = callback;
        view.getHolder().addCallback(this);
    }

    public void start() {
        if (running) {
            return;
        }
        generation++;
        running = true;
        firstFrame = false;
        thread = new Thread(this, "penlink-video-" + generation);
        thread.setPriority(Thread.MAX_PRIORITY);
        thread.start();
    }

    public void stop() {
        running = false;
        closeSocket();
        if (thread != null) {
            try {
                thread.join(2500);
            } catch (InterruptedException ignored) {
            }
            thread = null;
        }
    }

    @Override
    public void surfaceCreated(SurfaceHolder holder) {
        surface = holder.getSurface();
    }

    @Override
    public void surfaceChanged(SurfaceHolder holder, int format, int w, int h) {
        surface = holder.getSurface();
    }

    @Override
    public void surfaceDestroyed(SurfaceHolder holder) {
        // El propio hilo de decodificacion libera el codec al ver la superficie invalida.
        // Llamar stopCodec() desde aqui provoca CodecException 0x80001001.
        surface = null;
    }

    @Override
    public void run() {
        final int myGeneration = generation;
        while (running && generation == myGeneration) {
            try {
                if ("black".equals(mode)) {
                    connectForBlackMode();
                } else {
                    waitForSurface();
                    connectAndDecode();
                }
            } catch (ModeChange change) {
                // el servidor pidio cambiar de modo: reconectar de inmediato
                if (running && generation == myGeneration) {
                    sleep(250);
                }
            } catch (Exception exc) {
                if (running) {
                    String reason = exc.getClass().getSimpleName();
                    if (exc.getMessage() != null) {
                        reason += ": " + exc.getMessage();
                    }
                    Log.w(TAG, "desconectado: " + reason);
                    callback.onStatus("Reconectando: " + reason);
                }
            } finally {
                closeSocket();
                stopCodec();
            }
            if (running && generation == myGeneration) {
                sleep(1500);
            }
        }
    }

    private void waitForSurface() throws InterruptedException {
        long deadline = SystemClock.uptimeMillis() + 10000;
        while (running && (surface == null || !surface.isValid())) {
            if (SystemClock.uptimeMillis() > deadline) {
                throw new IllegalStateException("sin superficie de dibujo");
            }
            Thread.sleep(50);
        }
    }

    private JSONObject readConfig(DataInputStream in) throws Exception {
        byte[] magic = new byte[4];
        in.readFully(magic);
        if (magic[0] != Protocol.MAGIC[0] || magic[1] != Protocol.MAGIC[1]
                || magic[2] != Protocol.MAGIC[2] || magic[3] != Protocol.MAGIC[3]) {
            throw new IllegalStateException("protocolo desconocido");
        }
        int version = in.readUnsignedByte();
        if (version != Protocol.VERSION) {
            throw new IllegalStateException("version " + version);
        }
        int jsonLen = in.readInt();
        if (jsonLen <= 0 || jsonLen > 65536) {
            throw new IllegalStateException("configuracion invalida");
        }
        byte[] jsonBytes = new byte[jsonLen];
        in.readFully(jsonBytes);
        return new JSONObject(new String(jsonBytes, "UTF-8"));
    }

    /** Modo pantalla negra: solo mantenemos el socket y escuchamos cambios. */
    private void connectForBlackMode() throws Exception {
        callback.onStatus("Conectando con PenLink...");
        socket = Protocol.connect(Protocol.VIDEO_PORT);
        DataInputStream in = new DataInputStream(
                new BufferedInputStream(socket.getInputStream(), 1 << 20));
        JSONObject cfg = readConfig(in);
        mode = cfg.optString("mode", "black");
        callback.onMode(mode);
        callback.onStatus("");
        socket.setSoTimeout(1000);
        while (running) {
            int length;
            try {
                length = in.readInt();
            } catch (SocketTimeoutException timeout) {
                continue;
            }
            if (length < 1 || length > 65536) {
                throw new IllegalStateException("control invalido");
            }
            byte[] raw = new byte[length];
            in.readFully(raw);
            if ((raw[0] & 0xFE) == 0xFE) {
                JSONObject msg = new JSONObject(new String(raw, 1, length - 1, "UTF-8"));
                applyMode(msg.optString("mode", mode));
            }
        }
        throw new EOFException("fin del flujo");
    }

    private void applyMode(String newMode) throws ModeChange {
        if (newMode == null || newMode.isEmpty()) {
            return;
        }
        if (!newMode.equals(mode)) {
            mode = newMode;
            callback.onMode(mode);
            throw new ModeChange();
        }
        callback.onMode(mode);
    }

    private void connectAndDecode() throws Exception {
        callback.onStatus("Conectando con PenLink...");
        socket = Protocol.connect(Protocol.VIDEO_PORT);
        DataInputStream in = new DataInputStream(
                new BufferedInputStream(socket.getInputStream(), 1 << 20));
        JSONObject cfg = readConfig(in);
        mode = cfg.optString("mode", "mirror");
        callback.onMode(mode);
        width = cfg.optInt("w", 1920);
        height = cfg.optInt("h", 1080);
        // No cambiamos el tamano de la vista aqui: eso recrea la superficie
        // mientras configure() del codec esta en marcha (0x80001001).

        byte[] avcc = Base64.decode(cfg.optString("avcc", ""), Base64.DEFAULT);
        byte[] sps = Base64.decode(cfg.optString("sps", ""), Base64.DEFAULT);
        byte[] pps = Base64.decode(cfg.optString("pps", ""), Base64.DEFAULT);
        startCodec(width, height, avcc, sps, pps);

        callback.onStatus("Esperando imagen...");
        byte[] frame = new byte[512 * 1024];
        MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
        while (running && surface != null && surface.isValid()) {
            int length = in.readInt();
            if (length < 9 || length > MAX_FRAME) {
                throw new IllegalStateException("frame invalido " + length);
            }
            if (frame.length < length) {
                frame = new byte[Math.max(length, frame.length * 2)];
            }
            in.readFully(frame, 0, length);
            currentSeq = ByteBuffer.wrap(frame, 1, 8)
                    .order(ByteOrder.LITTLE_ENDIAN).getLong();
            // ACK al recibir: mantiene el credito fluyendo incluso si el
            // decodificador tarda en soltar el primer frame.
            try {
                socket.getOutputStream().write(new byte[]{0, 0, 0, 2, 0x7f, 0});
            } catch (Exception ignored) {
            }
            if ((frame[0] & 0xFE) == 0xFE) {
                JSONObject msg = new JSONObject(
                        new String(frame, 1, length - 1, "UTF-8"));
                applyMode(msg.optString("mode", mode));
                continue;
            }
            boolean key = (frame[0] & 1) != 0;
            int payload = length - 9;

            boolean queued = false;
            long deadline = SystemClock.uptimeMillis() + (key ? 600 : 12);
            while (running) {
                int index;
                try {
                    index = codec.dequeueInputBuffer(2000);
                } catch (Exception exc) {
                    throw new IllegalStateException("dequeueInput: " + exc);
                }
                if (index >= 0) {
                    ByteBuffer buffer = codec.getInputBuffer(index);
                    if (buffer == null) {
                        break;
                    }
                    byte[] sample = toAnnexB(frame, 9, payload);
                    buffer.clear();
                    buffer.put(sample);
                    long pts = SystemClock.uptimeMillis() * 1000;
                    try {
                        codec.queueInputBuffer(index, 0, sample.length, pts,
                                key ? MediaCodec.BUFFER_FLAG_KEY_FRAME : 0);
                    } catch (Exception exc) {
                        throw new IllegalStateException("queueInput: " + exc);
                    }
                    queued = true;
                    break;
                }
                drain(info);
                if (drainError != null) {
                    throw new IllegalStateException(drainError);
                }
                if (SystemClock.uptimeMillis() > deadline) {
                    break;
                }
            }
            if (!queued) {
                if (key) {
                    throw new IllegalStateException("decodificador saturado");
                }
                dropped++;
            }
            drain(info);
        }
        throw new EOFException("fin del flujo");
    }

    private void startCodec(int w, int h, byte[] avcc, byte[] sps, byte[] pps)
            throws Exception {
        stopCodec();
        MediaFormat format = MediaFormat.createVideoFormat(
                MediaFormat.MIMETYPE_VIDEO_AVC, w, h);
        // Huawei decodifica mejor el formato Annex B que el AVCC (length-prefixed).
        format.setByteBuffer("csd-0", ByteBuffer.wrap(annexB(sps)));
        format.setByteBuffer("csd-1", ByteBuffer.wrap(annexB(pps)));
        MediaCodec decoder = createDecoder();
        try {
            decoder.configure(format, surface, null, 0);
            decoder.start();
        } catch (Exception exc) {
            // El decoder de hardware de Huawei a veces rechaza la superficie;
            // probamos el decoder generico antes de rendirnos.
            try {
                decoder.release();
            } catch (Exception ignored) {
            }
            try {
                decoder = MediaCodec.createDecoderByType(
                        MediaFormat.MIMETYPE_VIDEO_AVC);
                decoder.configure(format, surface, null, 0);
                decoder.start();
            } catch (Exception second) {
                throw new IllegalStateException(
                        "configurar codec: " + exc + " / fallback: " + second);
            }
        }
        codec = decoder;
        drainError = null;
    }

    /** Prefiere un decodificador de hardware antes que el generico de software. */
    private static MediaCodec createDecoder() throws Exception {
        String hardware = null;
        String fallback = null;
        MediaCodecList list = new MediaCodecList(MediaCodecList.ALL_CODECS);
        for (MediaCodecInfo info : list.getCodecInfos()) {
            if (info.isEncoder()) {
                continue;
            }
            for (String type : info.getSupportedTypes()) {
                if (!type.equalsIgnoreCase(MediaFormat.MIMETYPE_VIDEO_AVC)) {
                    continue;
                }
                String name = info.getName();
                String lower = name.toLowerCase();
                // Secure-only decoders reject ordinary app surfaces. Some
                // Huawei builds list these before their usable AVC decoder.
                if (lower.contains("secure")) {
                    continue;
                }
                if (lower.contains("soft") || lower.contains("google")) {
                    fallback = name;
                    continue;
                }
                if (hardware == null) {
                    hardware = name;
                }
                if (lower.contains("hisi") || lower.contains("hi66")
                        || lower.contains("mtk") || lower.contains("qcom")
                        || lower.contains("exynos") || lower.contains("amlogic")) {
                    hardware = name;
                    break;
                }
            }
        }
        if (hardware != null) {
            try {
                return MediaCodec.createByCodecName(hardware);
            } catch (Exception ignored) {
            }
        }
        if (fallback != null) {
            return MediaCodec.createByCodecName(fallback);
        }
        return MediaCodec.createDecoderByType(MediaFormat.MIMETYPE_VIDEO_AVC);
    }

    /** Convierte AVCC (longitud de 4 bytes) a Annex B (start code). */
    private static byte[] toAnnexB(byte[] frame, int offset, int length) {
        ByteArrayOutputStream out = new ByteArrayOutputStream(length + 64);
        int pos = offset;
        int end = offset + length;
        while (pos + 4 <= end) {
            int nalLength = ((frame[pos] & 0xff) << 24)
                    | ((frame[pos + 1] & 0xff) << 16)
                    | ((frame[pos + 2] & 0xff) << 8)
                    | (frame[pos + 3] & 0xff);
            if (nalLength <= 0 || pos + 4 + nalLength > end) {
                break;
            }
            out.write(0);
            out.write(0);
            out.write(0);
            out.write(1);
            out.write(frame, pos + 4, nalLength);
            pos += 4 + nalLength;
        }
        return out.toByteArray();
    }

    private static byte[] annexB(byte[] nal) {
        if (nal.length >= 4 && nal[0] == 0 && nal[1] == 0
                && (nal[2] == 1 || (nal[2] == 0 && nal[3] == 1))) {
            return nal;
        }
        byte[] out = new byte[nal.length + 4];
        out[0] = 0;
        out[1] = 0;
        out[2] = 0;
        out[3] = 1;
        System.arraycopy(nal, 0, out, 4, nal.length);
        return out;
    }

    private void drain(MediaCodec.BufferInfo info) {
        MediaCodec decoder = codec;
        if (decoder == null) {
            return;
        }
        while (true) {
            int index;
            try {
                index = decoder.dequeueOutputBuffer(info, 0);
            } catch (Exception exc) {
                drainError = "drain dequeue: " + exc;
                return;
            }
            if (index >= 0) {
                try {
                    decoder.releaseOutputBuffer(index, true);
                    // Aviso de frame renderizado para medir latencia real.
                    try {
                        byte[] msg = new byte[13];
                        msg[0] = 0;
                        msg[1] = 0;
                        msg[2] = 0;
                        msg[3] = 9;
                        msg[4] = (byte) 0x7e;
                        ByteBuffer.wrap(msg, 5, 8).order(ByteOrder.LITTLE_ENDIAN)
                                .putLong(currentSeq);
                        socket.getOutputStream().write(msg);
                    } catch (Exception ignored) {
                    }
                } catch (Exception exc) {
                    drainError = "drain release: " + exc;
                    return;
                }
                if (!firstFrame) {
                    firstFrame = true;
                    callback.onFirstFrame();
                }
            } else if (index == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                // No tocamos el layout: la superficie debe permanecer estable.
            } else {
                break;
            }
        }
    }

    private void stopCodec() {
        MediaCodec decoder = codec;
        codec = null;
        if (decoder != null) {
            try {
                decoder.stop();
            } catch (Exception ignored) {
            }
            try {
                decoder.release();
            } catch (Exception ignored) {
            }
        }
    }

    private void closeSocket() {
        Socket current = socket;
        socket = null;
        if (current != null) {
            try {
                current.close();
            } catch (Exception ignored) {
            }
        }
    }

    private static void sleep(long millis) {
        try {
            Thread.sleep(millis);
        } catch (InterruptedException ignored) {
        }
    }
}
