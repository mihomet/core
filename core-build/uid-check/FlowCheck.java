package org.mihomet.uidcheck;

import android.app.Activity;
import android.app.Instrumentation;
import android.os.Bundle;
import android.os.Process;
import android.os.SystemClock;
import java.io.File;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.concurrent.TimeUnit;

/** Two test-only packages. The socket owner never executes the matcher. */
public final class FlowCheck extends Instrumentation {
    private Bundle args;

    @Override public void onCreate(Bundle input) {
        super.onCreate(input);
        args = input;
        start();
    }

    @Override public void onStart() {
        Bundle result = new Bundle();
        int code = Activity.RESULT_CANCELED;
        try {
            if (Process.myUid() < 10000) throw new AssertionError("expected an app process");
            if (getContext().getPackageName().endsWith(".owner")) {
                holdSockets();
            } else {
                result.putString("tcp", check("tcp"));
                result.putString("udp", check("udp"));
                result.putString("ipc", check("ipc"));
            }
            result.putInt("caller", Process.myUid());
            result.putString("status", "PASS");
            code = Activity.RESULT_OK;
        } catch (Throwable failure) {
            result.putString("error", failure.toString());
        }
        finish(code, result);
    }

    private void holdSockets() throws Exception {
        InetAddress loopback = InetAddress.getByName("127.0.0.1");
        try (ServerSocket listener = new ServerSocket(0, 1, loopback);
             Socket client = new Socket(loopback, listener.getLocalPort());
             Socket accepted = listener.accept();
             DatagramSocket udp = new DatagramSocket();
             DatagramSocket sink = new DatagramSocket(0, loopback)) {
            udp.send(new DatagramPacket(new byte[]{1}, 1, loopback, sink.getLocalPort()));
            sink.setSoTimeout(2000);
            sink.receive(new DatagramPacket(new byte[1], 1));
            String row = Process.myUid() + " " + client.getLocalPort() + " " + listener.getLocalPort()
                    + " " + udp.getLocalPort() + " " + sink.getLocalPort();
            File dir = getContext().getFilesDir();
            Files.write(new File(dir, "ready").toPath(), row.getBytes(StandardCharsets.US_ASCII));
            long end = SystemClock.elapsedRealtime() + 90000;
            while (!new File(dir, "finish").exists()) {
                if (SystemClock.elapsedRealtime() >= end) throw new AssertionError("owner deadline");
                Thread.sleep(100);
            }
        }
    }

    private String check(String kind) throws Exception {
        String exe = getContext().getApplicationInfo().nativeLibraryDir + "/libuidtest.so";
        File output = new File(getContext().getFilesDir(), kind + ".log");
        String test = kind.equals("ipc") ? "TestAndroidUIDRouting" : "TestAndroidUIDNativeFlow";
        ProcessBuilder pb = new ProcessBuilder(exe, "-test.v", "-test.run=^" + test + "$", "-test.timeout=15s");
        pb.redirectErrorStream(true).redirectOutput(output);
        pb.environment().put("GOMAXPROCS", "2");
        if (!kind.equals("ipc")) {
            pb.environment().put("MIHOMET_TEST_UID_OWNER", args.getString("uid"));
            pb.environment().put("MIHOMET_TEST_UID_NETWORK", kind);
            for (String end : new String[]{"LOCAL", "REMOTE"}) {
                String port = args.getString(kind + end);
                pb.environment().put("MIHOMET_TEST_UID_" + end, "127.0.0.1:" + Integer.parseInt(port));
            }
        }
        java.lang.Process child = pb.start();
        if (!child.waitFor(20, TimeUnit.SECONDS)) {
            child.destroyForcibly();
            if (!child.waitFor(2, TimeUnit.SECONDS)) throw new AssertionError("child not reaped");
            throw new AssertionError("test deadline");
        }
        String log = new String(Files.readAllBytes(output.toPath()), StandardCharsets.UTF_8);
        if (child.exitValue() != 0 || !log.contains("--- PASS: " + test + " ") || log.contains("SKIP")) {
            throw new AssertionError(kind + " exit=" + child.exitValue() + " " + log);
        }
        return log;
    }
}
