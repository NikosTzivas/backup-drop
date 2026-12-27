package gr.tzivas.backupdrop.join;

import java.io.*;
import java.security.MessageDigest;
import java.util.*;

public class PartsTest {
    static void check(boolean ok, String what) { if (!ok) throw new AssertionError(what); }

    public static void main(String[] args) throws Exception {
        final Random random = new Random(1);
        ByteArrayOutputStream whole = new ByteArrayOutputStream();
        List<Parts.Item> items = new ArrayList<Parts.Item>();
        for (int n : new int[]{4, 2, 5, 1, 3}) items.add(null);
        byte[][] data = new byte[5][];
        for (int i = 0; i < 5; i++) { data[i] = new byte[i < 4 ? 2_000_000 : 123]; random.nextBytes(data[i]); whole.write(data[i]); }
        items.clear();
        for (int n : new int[]{4, 2, 5, 1, 3}) items.add(new Parts.Item("a b.zip.00" + n, data[n - 1].length, data[n - 1]));
        items.add(new Parts.Item("notes.txt", 3, null));
        List<Parts.Group> g = Parts.group(items);
        check(g.size() == 1 && g.get(0).problems.isEmpty() && g.get(0).warnings.isEmpty(), "one clean group");
        Parts.Opener opener = new Parts.Opener() { public InputStream open(Parts.Item i) { return new ByteArrayInputStream((byte[]) i.source); } };
        Parts.Progress none = new Parts.Progress() { public void done(long b) { } };
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        String sha = Parts.join(g.get(0), opener, out, none);
        check(Arrays.equals(out.toByteArray(), whole.toByteArray()), "bytes in order");
        StringBuilder hex = new StringBuilder();
        for (byte b : MessageDigest.getInstance("SHA-256").digest(whole.toByteArray())) hex.append(String.format("%02x", b & 255));
        check(sha.equals(hex.toString()) && sha.equals(Parts.findSha("sha256: " + sha.toUpperCase())), "sha");
        items.remove(1); // 002
        check(Parts.group(items).get(0).problems.get(0).equals("Λείπουν: 002"), "missing");
        List<Parts.Item> full = Arrays.asList(new Parts.Item("x.001", Parts.FULL_PART, null), new Parts.Item("x.002", Parts.FULL_PART, null));
        check(!Parts.group(full).get(0).warnings.isEmpty(), "full last part warns");
        List<Parts.Item> twice = Arrays.asList(new Parts.Item("x.001", 1, null), new Parts.Item("x.001", 1, null));
        check(!Parts.group(twice).get(0).problems.isEmpty(), "duplicate");
        boolean failed = false;
        try { Parts.join(Parts.group(Arrays.asList(new Parts.Item("y.001", 9, new byte[3]))).get(0), opener, new ByteArrayOutputStream(), none); }
        catch (IOException e) { failed = true; }
        check(failed, "short read must fail");
        System.out.println("ALL JOIN TESTS PASSED");
    }
}
