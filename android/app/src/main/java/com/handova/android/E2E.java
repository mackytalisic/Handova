package com.handova.android;

import android.util.Base64;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.io.PushbackInputStream;
import java.security.GeneralSecurityException;
import java.security.SecureRandom;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/**
 * End-to-end encryption for PUBLIC-LINK (Cloudflare tunnel) transfers only. LAN / hotspot transfers never use it.
 *
 * Stream format (identical to windows/core/e2e.py and the browser page):
 *   body  = "HVE1" | salt(8, new per response) | chunk_0 | chunk_1 | ...
 *   chunk = AES-256-GCM(key, nonce, plaintext) = ciphertext | 16-byte tag, 64 KiB of plaintext per chunk except the last
 *   nonce = salt(8) | big-endian uint32 absolute chunk index (file offset / CHUNK)
 *   aad   = "HVE1" | 0x01 for the last chunk, 0x00 otherwise (so a stream cut at a chunk boundary fails its check)
 *
 * The key lives only in the link's URL fragment (#key=base64url), which is never sent in an HTTP request.
 * File names, sizes and folder listings stay visible to the tunnel edge; file content does not.
 */
final class E2E {
    static final String HEADER_NAME = "X-Handova-Enc";
    static final int CHUNK = 64 * 1024;
    static final int TAG = 16;
    static final int SALT = 8;
    static final byte[] MAGIC = {'H', 'V', 'E', '1'};
    static final int HEADER = MAGIC.length + SALT;
    private static final Pattern KEY = Pattern.compile("(?:^|[&#])key=([A-Za-z0-9_-]{43})(?:&|$)");
    private static final SecureRandom RNG = new SecureRandom();

    private E2E() {
    }

    static byte[] newKey() {
        byte[] k = new byte[32];
        RNG.nextBytes(k);
        return k;
    }

    static String b64u(byte[] b) {
        return Base64.encodeToString(b, Base64.URL_SAFE | Base64.NO_PADDING | Base64.NO_WRAP);
    }

    /** "key=..." / "#key=..." fragment -> base64url key string, or "" when there is no valid key. */
    static String keyFromFragment(String fragment) {
        if (fragment == null) return "";
        Matcher m = KEY.matcher("#" + (fragment.startsWith("#") ? fragment.substring(1) : fragment));
        return m.find() ? m.group(1) : "";
    }

    static byte[] decodeKey(String b64) {
        byte[] k = Base64.decode(b64, Base64.URL_SAFE | Base64.NO_PADDING | Base64.NO_WRAP);
        if (k.length != 32) throw new IllegalArgumentException("bad key length");
        return k;
    }

    static String withKey(String url, byte[] key) {
        int h = url.indexOf('#');
        String base = h >= 0 ? url.substring(0, h) : url;
        return key == null ? base : base + "#key=" + b64u(key);
    }

    /** Parses "v1; chunk=65536; start=N; size=M" -> {start, size}, or null when it is not a v1 header. */
    static long[] parseHeader(String v) {
        if (v == null || !v.trim().toLowerCase(java.util.Locale.ROOT).startsWith("v1")) return null;
        long start = 0, size = -1;
        for (String part : v.split(";")) {
            String[] kv = part.trim().split("=", 2);
            if (kv.length != 2) continue;
            try {
                if (kv[0].equals("start")) start = Long.parseLong(kv[1].trim());
                else if (kv[0].equals("size")) size = Long.parseLong(kv[1].trim());
                else if (kv[0].equals("chunk") && Long.parseLong(kv[1].trim()) != CHUNK) return null;
            } catch (NumberFormatException ignored) {
            }
        }
        return new long[]{start, size};
    }

    static String headerValue(long start, long size) {
        return "v1; chunk=" + CHUNK + "; start=" + start + "; size=" + size;
    }

    static long encLength(long plain) {
        long chunks = Math.max(1, (plain + CHUNK - 1) / CHUNK);
        return HEADER + plain + (long) TAG * chunks;
    }

    private static byte[] nonce(byte[] salt, long index) {
        byte[] n = new byte[12];
        System.arraycopy(salt, 0, n, 0, SALT);
        n[8] = (byte) (index >>> 24);
        n[9] = (byte) (index >>> 16);
        n[10] = (byte) (index >>> 8);
        n[11] = (byte) index;
        return n;
    }

    private static byte[] aad(boolean last) {
        return new byte[]{'H', 'V', 'E', '1', (byte) (last ? 1 : 0)};
    }

    private static Cipher cipher(int mode, byte[] key, byte[] salt, long index, boolean last) throws GeneralSecurityException {
        Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
        c.init(mode, new SecretKeySpec(key, "AES"), new GCMParameterSpec(128, nonce(salt, index)));
        c.updateAAD(aad(last));
        return c;
    }

    /** Reads until buf is full or the stream ends; returns the count (0 at EOF). */
    static int readFully(InputStream in, byte[] buf, int off, int len) throws IOException {
        int got = 0;
        while (got < len) {
            int n = in.read(buf, off + got, len - got);
            if (n < 0) break;
            got += n;
        }
        return got;
    }

    /**
     * Writes the encrypted stream of `src` to `out`. `limit` is the number of plaintext bytes to send
     * (-1 = until EOF). One chunk of look-ahead tells which chunk is the last. `startOffset` must be a multiple of
     * CHUNK. Returns the plaintext bytes sent; `progress` (may be null) is told after every chunk.
     */
    interface Progress {
        boolean chunk(int plainBytes);          // return false to stop (client blocked / share stopped)
    }

    static long encryptTo(byte[] key, InputStream src, OutputStream out, long limit, long startOffset, Progress progress)
            throws IOException {
        try {
            byte[] salt = new byte[SALT];
            RNG.nextBytes(salt);
            out.write(MAGIC);
            out.write(salt);
            byte[] cur = new byte[CHUNK], nxt = new byte[CHUNK];
            long left = limit;
            int curLen = readFully(src, cur, 0, left < 0 ? CHUNK : (int) Math.min(CHUNK, left));
            if (left >= 0) left -= curLen;
            long index = startOffset / CHUNK, sent = 0;
            while (true) {
                int nxtLen = 0;
                if (left != 0 && curLen == CHUNK) {
                    nxtLen = readFully(src, nxt, 0, left < 0 ? CHUNK : (int) Math.min(CHUNK, left));
                    if (left >= 0) left -= nxtLen;
                }
                boolean last = nxtLen == 0;
                out.write(cipher(Cipher.ENCRYPT_MODE, key, salt, index, last).doFinal(cur, 0, curLen));
                sent += curLen;
                index++;
                if (progress != null && !progress.chunk(curLen)) return sent;
                if (last) return sent;
                byte[] t = cur;
                cur = nxt;
                nxt = t;
                curLen = nxtLen;
            }
        } catch (GeneralSecurityException e) {
            throw new IOException("Encryption failed: " + e.getMessage(), e);
        }
    }

    /** Decrypting view of an encrypted response body. Any integrity failure surfaces as an IOException. */
    static final class DecryptStream extends InputStream {
        private final byte[] key;
        private final PushbackInputStream in;
        private final byte[] chunk = new byte[CHUNK + TAG];
        private byte[] salt;
        private byte[] plain = new byte[0];
        private int pos;
        private long index;
        private boolean done;

        DecryptStream(byte[] key, InputStream in, long startOffset) {
            this.key = key;
            this.in = new PushbackInputStream(in, 1);
            this.index = startOffset / CHUNK;
        }

        private boolean fill() throws IOException {
            if (done) return false;
            if (salt == null) {
                byte[] h = new byte[HEADER];
                if (readFully(in, h, 0, HEADER) != HEADER || h[0] != MAGIC[0] || h[1] != MAGIC[1] || h[2] != MAGIC[2] || h[3] != MAGIC[3])
                    throw new IOException("The sender's data is not an encrypted PasSend stream");
                salt = java.util.Arrays.copyOfRange(h, MAGIC.length, HEADER);
            }
            int n = readFully(in, chunk, 0, chunk.length);
            if (n < TAG) throw new IOException("The encrypted download ended early");
            boolean last = true;
            if (n == chunk.length) {
                int pk = in.read();
                if (pk >= 0) {
                    in.unread(pk);
                    last = false;
                }
            }
            try {
                plain = cipher(Cipher.DECRYPT_MODE, key, salt, index, last).doFinal(chunk, 0, n);
            } catch (GeneralSecurityException e) {
                throw new IOException("The encrypted download failed its integrity check (wrong key, or the data was altered or cut off)", e);
            }
            index++;
            pos = 0;
            done = last;
            return true;
        }

        @Override public int read() throws IOException {
            byte[] one = new byte[1];
            int n = read(one, 0, 1);
            return n < 0 ? -1 : one[0] & 0xff;
        }

        @Override public int read(byte[] b, int off, int len) throws IOException {
            if (len == 0) return 0;
            while (pos >= plain.length) {
                if (!fill()) return -1;
            }
            int n = Math.min(len, plain.length - pos);
            System.arraycopy(plain, pos, b, off, n);
            pos += n;
            return n;
        }

        @Override public void close() throws IOException {
            in.close();
        }
    }
}
