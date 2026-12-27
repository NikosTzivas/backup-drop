package gr.tzivas.backupdrop.join;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** The join logic, the same rules as the desktop app. No Android classes here, so it can be tested on a computer. */
public final class Parts {
    private static final Pattern PART = Pattern.compile("^(.+)\\.(\\d{3,9})$");
    private static final Pattern SHA = Pattern.compile("\\b[0-9a-fA-F]{64}\\b");
    static final long FULL_PART = 49L * 1024 * 1024; // the size the desktop app cuts at

    public static final class Item {
        final String name;
        final long size; // -1 when the system does not say
        final Object source;

        public Item(String name, long size, Object source) {
            this.name = name;
            this.size = size;
            this.source = source;
        }
    }

    public static final class Group {
        String base;
        final List<Item> parts = new ArrayList<Item>();
        final List<String> problems = new ArrayList<String>();
        final List<String> warnings = new ArrayList<String>();
        long bytes;
    }

    /** Where the bytes of a part come from. */
    public interface Opener {
        InputStream open(Item item) throws IOException;
    }

    public interface Progress {
        void done(long bytes);
    }

    public static List<Group> group(List<Item> items) {
        Map<String, TreeMap<Integer, List<Item>>> found = new TreeMap<String, TreeMap<Integer, List<Item>>>();
        for (Item item : items) {
            Matcher m = PART.matcher(item.name);
            if (!m.matches()) continue;
            TreeMap<Integer, List<Item>> numbers = found.get(m.group(1));
            if (numbers == null) found.put(m.group(1), numbers = new TreeMap<Integer, List<Item>>());
            int number = Integer.parseInt(m.group(2));
            if (!numbers.containsKey(number)) numbers.put(number, new ArrayList<Item>());
            numbers.get(number).add(item);
        }
        List<Group> groups = new ArrayList<Group>();
        for (Map.Entry<String, TreeMap<Integer, List<Item>>> entry : found.entrySet()) {
            Group g = new Group();
            g.base = entry.getKey();
            TreeMap<Integer, List<Item>> numbers = entry.getValue();
            StringBuilder missing = new StringBuilder();
            int count = 0;
            for (int n = 1; n <= numbers.lastKey() && count < 9; n++) {
                if (!numbers.containsKey(n)) {
                    if (++count < 9) missing.append(count > 1 ? ", " : "").append(three(n));
                    else missing.append(" …");
                }
            }
            if (count > 0) g.problems.add("Λείπουν: " + missing);
            for (Map.Entry<Integer, List<Item>> e : numbers.entrySet()) {
                if (e.getValue().size() > 1) g.problems.add("Το κομμάτι " + three(e.getKey()) + " υπάρχει δύο φορές.");
                Item item = e.getValue().get(0);
                g.parts.add(item);
                g.bytes += Math.max(item.size, 0);
            }
            long first = g.parts.get(0).size;
            for (int i = 1; i < g.parts.size() - 1; i++) {
                if (first >= 0 && g.parts.get(i).size != first) {
                    g.warnings.add("Το «" + g.parts.get(i).name + "» έχει άλλο μέγεθος από το πρώτο: ίσως δεν κατέβηκε ολόκληρο.");
                    break;
                }
            }
            if (g.parts.get(g.parts.size() - 1).size == FULL_PART) {
                g.warnings.add("Το τελευταίο κομμάτι είναι γεμάτο (49 MB): μάλλον λείπουν και επόμενα.");
            }
            groups.add(g);
        }
        return groups;
    }

    /** Writes the parts one after another. Returns the sha256 of everything written, in hex. */
    public static String join(Group group, Opener opener, OutputStream out, Progress progress) throws IOException {
        MessageDigest digest;
        try {
            digest = MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException e) {
            throw new IOException(e);
        }
        byte[] block = new byte[1 << 20];
        long done = 0;
        for (Item item : group.parts) {
            long read = 0;
            InputStream in = opener.open(item);
            if (in == null) throw new IOException("Δεν ανοίγει: " + item.name);
            try {
                for (int n = in.read(block); n >= 0; n = in.read(block)) {
                    out.write(block, 0, n);
                    digest.update(block, 0, n);
                    read += n;
                    done += n;
                    progress.done(done);
                }
            } finally {
                in.close();
            }
            if (item.size >= 0 && read != item.size) throw new IOException("Δεν διαβάστηκε ολόκληρο: " + item.name);
        }
        out.flush();
        StringBuilder hex = new StringBuilder();
        for (byte b : digest.digest()) hex.append(String.format("%02x", b & 0xff));
        return hex.toString();
    }

    /** The sha256 inside whatever the user pasted, or null. */
    public static String findSha(String text) {
        Matcher m = SHA.matcher(text);
        return m.find() ? m.group().toLowerCase() : null;
    }

    static String three(int n) {
        return String.format("%03d", n);
    }

    public static String human(long bytes) {
        String[] units = {"B", "KB", "MB", "GB", "TB"};
        double n = bytes;
        int i = 0;
        while (n >= 1024 && i < units.length - 1) {
            n /= 1024;
            i++;
        }
        return i == 0 ? bytes + " B" : String.format("%.1f %s", n, units[i]);
    }
}
