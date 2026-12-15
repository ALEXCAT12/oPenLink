// SPDX-License-Identifier: AGPL-3.0-only
package io.penlink.app;

import java.net.InetSocketAddress;
import java.net.Socket;

/** Constantes compartidas con el daemon de Linux. */
final class Protocol {
    static final String HOST = "127.0.0.1";
    static final int VIDEO_PORT = 47654;
    static final int INPUT_PORT = 47655;
    static final byte[] MAGIC = {'P', 'N', 'L', 'K'};
    static final int VERSION = 1;

    static final int TYPE_HOVER = 1;
    static final int TYPE_DOWN = 2;
    static final int TYPE_UP = 3;
    static final int TYPE_LEAVE = 4;

    static final int TOOL_PEN = 1;
    static final int TOOL_ERASER = 2;

    static Socket connect(int port) throws Exception {
        Socket socket = new Socket();
        socket.setTcpNoDelay(true);
        socket.setReceiveBufferSize(1 << 20);
        socket.setSendBufferSize(64 * 1024);
        socket.connect(new InetSocketAddress(HOST, port), 2500);
        return socket;
    }

    private Protocol() {
    }
}
