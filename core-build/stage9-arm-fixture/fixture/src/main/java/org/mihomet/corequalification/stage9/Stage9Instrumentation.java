package org.mihomet.corequalification.stage9;

import android.app.Instrumentation;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.system.Os;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStreamWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.TimeUnit;

/** Test-only entry point; it executes only APK-installed native-library files. */
public final class Stage9Instrumentation extends Instrumentation {
    private static final String PACKAGE = "org.mihomet.corequalification.stage9";
    private static final String VERSION = "v1.19.34-local-stage8-da129c9";
    private static final String ARM64_SHA = "5ae1a1a01cca25e6bd50e92cfb000fd685c6ee1d14fafb46e0cbe40c4a0cd8b9";
    private static final String X86_64_SHA = "60a55a595be03e87b13d78a4be52c0d83fae779d61ced8ebd09e20503825131d";
    private static final String ARM64_PROBE_SHA = "712ebdf2c137614fde29ba8db524f9c4996b2fb95cce4bb119f5dd137d3a793d";
    private static final String X86_64_PROBE_SHA = "d77466b5898d134821cc8885bb10bda00725c2c26de3f0168107bab3aa874343";
    private static final long DEADLINE_MS = 180_000L;
    private static final int OUTPUT_LIMIT = 1024 * 1024;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        start();
    }

    @Override public void onStart() {
        super.onStart();
        Thread worker = new Thread(this::runFixture, "stage9-fixture-worker");
        worker.start();
    }

    private void runFixture() {
        Bundle result = new Bundle();
        Process child = null;
        OutputCapture stdoutCapture = null;
        OutputCapture stderrCapture = null;
        long started = SystemClock.elapsedRealtime();
        File filesDir = getTargetContext().getFilesDir();
        File output = new File(filesDir, "stage9-summary.json");
        File work = new File(filesDir, "stage9-work");
        int probeExit = -1;
        boolean reaped = false;
        boolean streamsDrained = true;
        String failure = null;
        int instrumentationExit = 1;
        try {
            if (work.exists() || !work.mkdir()) throw new IOException("fresh private work directory unavailable");
            if (!PACKAGE.equals(getTargetContext().getPackageName())) throw new IllegalStateException("unexpected fixture package");
            int uid = Os.getuid();
            int euid = Os.geteuid();
            int appUid = getTargetContext().getApplicationInfo().uid;
            if (uid < 10000 || euid < 10000 || uid != euid || uid != appUid) {
                throw new IllegalStateException("fixture is not running as ordinary app uid/euid: " + uid + "/" + euid);
            }

            File nativeDir = new File(getTargetContext().getApplicationInfo().nativeLibraryDir).getCanonicalFile();
            String abi = installedAbi(nativeDir);
            String coreName = abi.equals("arm64-v8a") ? "libmihomo-arm64-v8a.so" : "libmihomo-x86_64.so";
            String expectedCoreHash = abi.equals("arm64-v8a") ? ARM64_SHA : X86_64_SHA;
            String expectedProbeHash = abi.equals("arm64-v8a") ? ARM64_PROBE_SHA : X86_64_PROBE_SHA;
            long expectedCoreSize = abi.equals("arm64-v8a") ? 64_425_856L : 69_268_384L;
            File core = new File(nativeDir, coreName).getCanonicalFile();
            File probe = new File(nativeDir, "libstage9probe.so").getCanonicalFile();
            requireFile(core);
            requireFile(probe);
            if (!core.getParentFile().equals(nativeDir) || !probe.getParentFile().equals(nativeDir)) {
                throw new IOException("native executables are outside the installed nativeLibraryDir");
            }
            String nativePath = nativeDir.getAbsolutePath();
            if (!nativePath.startsWith("/data/app/") || !nativePath.contains("/lib/")) {
                throw new IOException("native files are not from the package-manager installed APK: " + nativePath);
            }
            String coreSha = sha256(core);
            String probeSha = sha256(probe);
            if (!expectedCoreHash.equals(coreSha) || core.length() != expectedCoreSize) {
                throw new IllegalStateException("installed core identity mismatch sha=" + coreSha + " size=" + core.length());
            }
            if (!expectedProbeHash.equals(probeSha)) throw new IllegalStateException("installed probe hash mismatch: " + probeSha);
            if (!core.canExecute() || !probe.canExecute()) throw new IOException("installed native file is not executable");
            if (core.canWrite() || probe.canWrite() || nativeDir.canWrite()) throw new IOException("installed native identity is writable");

            File stdout = new File(work, "probe.stdout");
            File stderr = new File(work, "probe.stderr");
            List<String> command = new ArrayList<>();
            command.add(probe.getAbsolutePath());
            add(command, "-mode", "installed-native");
            add(command, "-selected", core.getAbsolutePath());
            add(command, "-new-image", core.getAbsolutePath());
            add(command, "-new-sha256", coreSha);
            add(command, "-work", work.getAbsolutePath());
            add(command, "-version", VERSION);
            add(command, "-fixture-package", PACKAGE);
            ProcessBuilder builder = new ProcessBuilder(command).directory(work);
            builder.environment().put("GOMAXPROCS", "2");
            builder.environment().put("GOMEMLIMIT", "512MiB");
            child = builder.start();
            stdoutCapture = new OutputCapture(child.getInputStream(), stdout, "stage9-probe-stdout");
            stderrCapture = new OutputCapture(child.getErrorStream(), stderr, "stage9-probe-stderr");
            stdoutCapture.start();
            stderrCapture.start();

            boolean done = child.waitFor(DEADLINE_MS, TimeUnit.MILLISECONDS);
            if (!done) throw new IOException("probe deadline exceeded");
            probeExit = child.exitValue();
            reaped = !child.isAlive();
            streamsDrained = stdoutCapture.finish(5_000) && stderrCapture.finish(5_000);
            if (!streamsDrained) throw new IOException("probe output readers did not terminate within bound");
            if (stdoutCapture.error != null) throw stdoutCapture.error;
            if (stderrCapture.error != null) throw stderrCapture.error;

            File raw = new File(work, "result.json");
            if (raw.isFile()) copy(raw, new File(filesDir, "stage9-probe-result.json"));
            if (probeExit != 0 || !raw.isFile()) throw new IOException("probe exit=" + probeExit + " resultPresent=" + raw.isFile());
            JSONObject probeResult = new JSONObject(readText(raw));
            int childUid = probeResult.optInt("uid", -1);
            int childEuid = probeResult.optInt("effectiveUID", -1);
            if (childUid < 10000 || childUid != uid || childEuid != euid) {
                throw new IllegalStateException("probe uid/euid mismatch: " + childUid + "/" + childEuid);
            }
            if (!"PASS".equals(probeResult.optString("result")) || probeResult.optInt("exitCode", 1) != 0) {
                throw new IOException("probe result is not a verified PASS: " + probeResult);
            }
            if (!"installed-native".equals(probeResult.optString("mode"))
                    || !PACKAGE.equals(probeResult.optString("fixturePackage"))
                    || !core.getAbsolutePath().equals(probeResult.optString("selectedPath"))
                    || !coreSha.equals(probeResult.optString("coreSha256"))) {
                throw new IOException("probe result identity does not match installed image");
            }
            requireInstalledPassRecord(probeResult.optJSONArray("records"));

            result.putString("result", "PASS");
            result.putInt("exitCode", 0);
            result.putInt("probeExitCode", probeExit);
            result.putInt("uid", uid);
            result.putInt("effectiveUid", euid);
            result.putInt("childUid", childUid);
            result.putInt("childEffectiveUid", childEuid);
            result.putString("package", PACKAGE);
            result.putString("version", VERSION);
            result.putString("abi", abi);
            result.putString("selinuxContext", readSelinuxContext());
            result.putString("nativeLibraryDir", nativePath);
            result.putString("installedApk", getTargetContext().getApplicationInfo().sourceDir);
            result.putString("core", core.getAbsolutePath());
            result.putLong("coreSize", core.length());
            result.putString("coreSha256", coreSha);
            result.putString("probe", probe.getAbsolutePath());
            result.putString("probeSha256", probeSha);
            result.putString("stdout", stdout.getAbsolutePath());
            result.putLong("stdoutBytes", stdoutCapture.stored);
            result.putLong("stdoutTotalBytes", stdoutCapture.total);
            result.putBoolean("stdoutTruncated", stdoutCapture.truncated);
            result.putString("stderr", stderr.getAbsolutePath());
            result.putLong("stderrBytes", stderrCapture.stored);
            result.putLong("stderrTotalBytes", stderrCapture.total);
            result.putBoolean("stderrTruncated", stderrCapture.truncated);
            result.putLong("elapsedMs", SystemClock.elapsedRealtime() - started);
            result.putBoolean("childReaped", reaped);
            result.putBoolean("streamsDrained", streamsDrained);
            result.putBoolean("boundedCleanup", reaped && streamsDrained);
            instrumentationExit = 0;
        } catch (Throwable error) {
            failure = error.toString();
            if (child != null) probeExit = safeExitCode(child);
        } finally {
            boolean cleanupReaped = reap(child);
            if (child != null) reaped = cleanupReaped;
            if (stdoutCapture != null && !stdoutCapture.finish(5_000)) streamsDrained = false;
            if (stderrCapture != null && !stderrCapture.finish(5_000)) streamsDrained = false;
            if (!reaped || !streamsDrained) {
                instrumentationExit = 1;
                if (failure == null) failure = "owned child/output cleanup did not complete";
            }
            if (instrumentationExit != 0) {
                File raw = new File(work, "result.json");
                if (!raw.isFile()) {
                    Bundle nativeFailure = new Bundle();
                    nativeFailure.putString("result", "FAIL");
                    nativeFailure.putInt("exitCode", probeExit < 0 ? 1 : probeExit);
                    nativeFailure.putString("mode", "installed-native");
                    nativeFailure.putString("fixturePackage", PACKAGE);
                    nativeFailure.putInt("uid", safeUid());
                    nativeFailure.putInt("effectiveUID", safeEuid());
                    nativeFailure.putBoolean("nativeExecutionStarted", child != null);
                    nativeFailure.putString("error", failure == null ? "fixture failed before native result was produced" : failure);
                    try { writeProbeFailure(raw, nativeFailure); } catch (Throwable ignored) { }
                }
                File exportedRaw = new File(filesDir, "stage9-probe-result.json");
                if (!exportedRaw.isFile() && raw.isFile()) {
                    try { copy(raw, exportedRaw); } catch (Throwable ignored) { }
                }
                result.putString("result", "FAIL");
                result.putInt("exitCode", 1);
                result.putInt("probeExitCode", probeExit);
                result.putInt("uid", safeUid());
                result.putInt("effectiveUid", safeEuid());
                result.putString("package", PACKAGE);
                result.putString("selinuxContext", safeSelinuxContext());
                result.putString("error", failure == null ? "unknown fixture failure" : failure);
            }
            result.putLong("elapsedMs", SystemClock.elapsedRealtime() - started);
            result.putBoolean("childReaped", reaped);
            result.putBoolean("streamsDrained", streamsDrained);
            result.putBoolean("boundedCleanup", reaped && streamsDrained);
            try {
                writeJson(output, result);
            } catch (Throwable writeError) {
                instrumentationExit = 1;
                result.putString("result", "FAIL");
                result.putInt("exitCode", 1);
                result.putString("error", "could not write summary: " + writeError);
            }
            finish(instrumentationExit, result);
        }
    }

    private static String installedAbi(File nativeDir) throws IOException {
        for (String abi : Build.SUPPORTED_ABIS) {
            if ((abi.equals("arm64-v8a") || abi.equals("x86_64"))
                    && new File(nativeDir, abi.equals("arm64-v8a") ? "libmihomo-arm64-v8a.so" : "libmihomo-x86_64.so").isFile()) {
                return abi;
            }
        }
        throw new IOException("unsupported or unprovisioned installed ABI at " + nativeDir);
    }

    private static void requireInstalledPassRecord(JSONArray records) throws Exception {
        if (records == null) throw new IOException("probe result has no records");
        boolean syntheticPass = false;
        boolean finalPass = false;
        for (int i = 0; i < records.length(); i++) {
            JSONObject item = records.optJSONObject(i);
            if (item == null) continue;
            String name = item.optString("case");
            if ("installed-native-synthetic-pass".equals(name)
                    && item.optBoolean("scopedCostFallbackTCPUDP")
                    && item.optBoolean("boundedCleanup")) syntheticPass = true;
            if ("PASS".equals(name) && item.optBoolean("allOwnedCoreProcessesReaped")) finalPass = true;
        }
        if (!syntheticPass || !finalPass) throw new IOException("probe lacks installed-native and all-children-reaped evidence");
    }

    private static String readSelinuxContext() throws IOException {
        return new String(Files.readAllBytes(Paths.get("/proc/self/attr/current")), StandardCharsets.UTF_8).trim();
    }
    private static String safeSelinuxContext() {
        try { return readSelinuxContext(); } catch (IOException ignored) { return "unavailable"; }
    }
    private static int safeUid() { try { return Os.getuid(); } catch (Throwable ignored) { return -1; } }
    private static int safeEuid() { try { return Os.geteuid(); } catch (Throwable ignored) { return -1; } }

    private static int safeExitCode(Process child) {
        if (child == null) return -1;
        try { return child.exitValue(); } catch (IllegalThreadStateException e) { return -1; }
    }

    private static boolean reap(Process child) {
        if (child == null) return true;
        boolean interrupted = false;
        try {
            if (child.isAlive()) child.destroy();
            long gracefulDeadline = SystemClock.elapsedRealtime() + 3_000;
            while (child.isAlive() && SystemClock.elapsedRealtime() < gracefulDeadline) {
                try { child.waitFor(Math.max(1, gracefulDeadline - SystemClock.elapsedRealtime()), TimeUnit.MILLISECONDS); }
                catch (InterruptedException ignored) { interrupted = true; }
            }
            if (child.isAlive()) child.destroyForcibly();
            long forceDeadline = SystemClock.elapsedRealtime() + 5_000;
            while (child.isAlive() && SystemClock.elapsedRealtime() < forceDeadline) {
                try { child.waitFor(Math.max(1, forceDeadline - SystemClock.elapsedRealtime()), TimeUnit.MILLISECONDS); }
                catch (InterruptedException ignored) { interrupted = true; }
            }
            return !child.isAlive();
        } finally {
            if (interrupted) Thread.currentThread().interrupt();
        }
    }

    private static String readText(File file) throws IOException {
        return new String(Files.readAllBytes(file.toPath()), StandardCharsets.UTF_8);
    }
    private static void add(List<String> command, String key, String value) { command.add(key); command.add(value); }
    private static void requireFile(File file) throws IOException { if (!file.isFile()) throw new IOException("missing native file: " + file); }
    private static void copy(File from, File to) throws IOException {
        requireFile(from);
        try (FileInputStream in = new FileInputStream(from); FileOutputStream out = new FileOutputStream(to)) {
            byte[] buf = new byte[8192]; int n;
            while ((n = in.read(buf)) != -1) if (n > 0) out.write(buf, 0, n);
        }
    }
    private static String sha256(File file) throws Exception {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (FileInputStream in = new FileInputStream(file)) {
            byte[] buf = new byte[1024 * 1024]; int n;
            while ((n = in.read(buf)) != -1) if (n > 0) digest.update(buf, 0, n);
        }
        StringBuilder value = new StringBuilder();
        for (byte b : digest.digest()) value.append(String.format(Locale.ROOT, "%02x", b));
        return value.toString();
    }
    private static void writeProbeFailure(File file, Bundle result) throws Exception {
        JSONObject json = new JSONObject();
        for (String key : result.keySet()) json.put(key, result.get(key));
        try (OutputStreamWriter out = new OutputStreamWriter(new FileOutputStream(file), StandardCharsets.UTF_8)) {
            out.write(json.toString());
            out.write('\n');
        }
    }
    private static void writeJson(File file, Bundle result) throws Exception {
        JSONObject json = new JSONObject();
        for (String key : result.keySet()) json.put(key, result.get(key));
        try (OutputStreamWriter out = new OutputStreamWriter(new FileOutputStream(file), StandardCharsets.UTF_8)) {
            out.write(json.toString());
            out.write('\n');
        }
    }

    private static final class OutputCapture implements Runnable {
        private final InputStream input;
        private final File output;
        private final Thread thread;
        private volatile IOException error;
        private volatile long total;
        private volatile long stored;
        private volatile boolean truncated;

        OutputCapture(InputStream input, File output, String name) {
            this.input = input;
            this.output = output;
            this.thread = new Thread(this, name);
        }
        void start() { thread.start(); }
        @Override public void run() {
            try (InputStream in = input; FileOutputStream out = new FileOutputStream(output)) {
                byte[] buffer = new byte[8192]; int n;
                while ((n = in.read(buffer)) != -1) {
                    if (n == 0) continue;
                    total += n;
                    int keep = (int) Math.min(n, Math.max(0, OUTPUT_LIMIT - stored));
                    if (keep > 0) { out.write(buffer, 0, keep); stored += keep; }
                    if (keep < n) truncated = true;
                }
            } catch (IOException e) { error = e; }
        }
        boolean finish(long timeoutMs) {
            if (!thread.isAlive()) return true;
            boolean interrupted = false;
            try {
                try { thread.join(timeoutMs); } catch (InterruptedException ignored) { interrupted = true; }
                if (thread.isAlive()) {
                    try { input.close(); } catch (IOException ignored) { }
                    try { thread.join(1_000); } catch (InterruptedException ignored) { interrupted = true; }
                }
                return !thread.isAlive();
            } finally {
                if (interrupted) Thread.currentThread().interrupt();
            }
        }
    }
}
