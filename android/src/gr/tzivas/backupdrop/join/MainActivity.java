package gr.tzivas.backupdrop.join;

import android.app.Activity;
import android.content.ClipData;
import android.content.Intent;
import android.database.Cursor;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.provider.DocumentsContract;
import android.provider.OpenableColumns;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** One screen: choose the downloaded parts, check them, join them into one file. No permissions, no internet. */
public class MainActivity extends Activity {
    private static final int PICK_FILES = 1, PICK_FOLDER = 2, SAVE = 3;
    private static final int GREEN = 0xFF1F9D6B, RED = 0xFFC0392B, AMBER = 0xFF9A6700, GREY = 0xFF5F6B76, DARK = 0xFF15202B;

    /** Everything chosen so far, by address, so picking twice does not count a part twice. */
    private final Map<String, Parts.Item> chosen = new LinkedHashMap<String, Parts.Item>();
    private final List<Button> buttons = new ArrayList<Button>();
    private LinearLayout groups;
    private EditText sha;
    private ProgressBar bar;
    private TextView status;
    private Parts.Group pending;
    private boolean busy;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(0xFFF3F5F7);
        scroll.setFitsSystemWindows(true);
        FrameLayout holder = new FrameLayout(this);
        LinearLayout card = column();
        card.setBackground(box(Color.WHITE, 0xFFE2E6EA));
        card.setPadding(dp(20), dp(20), dp(20), dp(20));
        int screen = getResources().getDisplayMetrics().widthPixels;
        FrameLayout.LayoutParams middle = new FrameLayout.LayoutParams(Math.min(screen - dp(24), dp(720)),
                ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER_HORIZONTAL);
        middle.setMargins(0, dp(24), 0, dp(24));
        holder.addView(card, middle);
        scroll.addView(holder);

        card.addView(text("Ένωση κομματιών", 24, DARK));
        card.addView(text("Για backup που στάλθηκε σε μέρη (.001, .002, …). Κατέβασέ τα όλα από το Telegram στο tablet "
                + "και διάλεξέ τα εδώ.", 15, GREY));
        LinearLayout row = new LinearLayout(this);
        row.addView(button("Κομμάτια…", new View.OnClickListener() {
            public void onClick(View v) {
                Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*");
                startActivityForResult(i.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true), PICK_FILES);
            }
        }));
        row.addView(button("Φάκελος…", new View.OnClickListener() {
            public void onClick(View v) {
                startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE), PICK_FOLDER);
            }
        }));
        row.addView(button("Καθαρισμός", new View.OnClickListener() {
            public void onClick(View v) {
                chosen.clear();
                sha.setText("");
                status.setText("");
                bar.setVisibility(View.GONE);
                show();
            }
        }));
        card.addView(row);
        groups = column();
        card.addView(groups);
        sha = new EditText(this);
        sha.setHint("sha256 από το σχόλιο του τελευταίου κομματιού (προαιρετικό)");
        sha.setTextSize(14);
        sha.setSingleLine(true);
        card.addView(sha);
        bar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        bar.setMax(1000);
        bar.setVisibility(View.GONE);
        card.addView(bar);
        status = text("", 16, DARK);
        status.setTextIsSelectable(true);
        card.addView(status);
        setContentView(scroll);
        show();
    }

    // ---------- choosing ----------
    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        if (result != RESULT_OK || data == null) return;
        if (request == SAVE) {
            if (pending != null && data.getData() != null) join(pending, data.getData());
            return;
        }
        try {
            if (request == PICK_FOLDER) {
                addFolder(data.getData());
            } else {
                ClipData many = data.getClipData();
                if (many != null) {
                    for (int i = 0; i < many.getItemCount(); i++) addFile(many.getItemAt(i).getUri());
                } else if (data.getData() != null) {
                    addFile(data.getData());
                }
            }
            status.setText("");
        } catch (RuntimeException e) {
            say("Δεν μπόρεσα να διαβάσω τα αρχεία: " + e.getMessage(), RED);
        }
        show();
    }

    private void addFile(Uri uri) {
        Cursor c = getContentResolver().query(uri, new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE}, null, null, null);
        if (c == null) return;
        try {
            if (c.moveToFirst() && c.getString(0) != null) {
                chosen.put(uri.toString(), new Parts.Item(c.getString(0), c.isNull(1) ? -1 : c.getLong(1), uri));
            }
        } finally {
            c.close();
        }
    }

    private void addFolder(Uri tree) {
        Uri children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree));
        Cursor c = getContentResolver().query(children, new String[]{DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                DocumentsContract.Document.COLUMN_DISPLAY_NAME, DocumentsContract.Document.COLUMN_SIZE}, null, null, null);
        if (c == null) return;
        try {
            while (c.moveToNext()) {
                Uri uri = DocumentsContract.buildDocumentUriUsingTree(tree, c.getString(0));
                if (c.getString(1) != null) {
                    chosen.put(uri.toString(), new Parts.Item(c.getString(1), c.isNull(2) ? -1 : c.getLong(2), uri));
                }
            }
        } finally {
            c.close();
        }
    }

    private void show() {
        groups.removeAllViews();
        List<Parts.Group> found = Parts.group(new ArrayList<Parts.Item>(chosen.values()));
        if (found.isEmpty()) {
            groups.addView(text(chosen.isEmpty() ? "Δεν έχεις φορτώσει κομμάτια ακόμα."
                    : "Δεν βρήκα αρχεία που τελειώνουν σε .001, .002, …", 15, GREY));
        }
        for (final Parts.Group g : found) {
            LinearLayout box = column();
            box.setBackground(box(0xFFF8FAFB, g.problems.isEmpty() ? GREEN : RED));
            box.setPadding(dp(14), dp(10), dp(14), dp(10));
            box.addView(text(g.base, 17, DARK));
            box.addView(text(g.parts.size() + " κομμάτια · " + Parts.human(g.bytes) + " · έως το "
                    + g.parts.get(g.parts.size() - 1).name.substring(g.base.length()), 14, GREY));
            for (String problem : g.problems) box.addView(text("✗ " + problem, 14, RED));
            for (String warning : g.warnings) box.addView(text("⚠️ " + warning, 14, AMBER));
            if (g.problems.isEmpty()) {
                box.addView(button("Ένωση και αποθήκευση…", new View.OnClickListener() {
                    public void onClick(View v) {
                        if (busy) return;
                        pending = g;
                        Intent i = new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                                .setType("application/octet-stream").putExtra(Intent.EXTRA_TITLE, g.base);
                        startActivityForResult(i, SAVE);
                    }
                }));
            }
            LinearLayout.LayoutParams gap = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT);
            gap.setMargins(0, dp(10), 0, 0);
            groups.addView(box, gap);
        }
    }

    // ---------- joining ----------
    private void join(final Parts.Group group, final Uri target) {
        for (Parts.Item item : group.parts) {
            if (item.source.equals(target)) {
                say("Δώσε άλλο όνομα: διάλεξες να γράψεις πάνω σε κομμάτι.", RED);
                return;
            }
        }
        final String expected = Parts.findSha(sha.getText().toString());
        if (expected == null && sha.getText().toString().trim().length() > 0) {
            say("Αυτό που έγραψες δεν είναι sha256. Σβήσ' το ή επικόλλησέ το ολόκληρο.", RED);
            return;
        }
        setBusy(true);
        say("Ενώνω… μην κλείσεις το app.", DARK);
        bar.setProgress(0);
        bar.setVisibility(View.VISIBLE);
        new Thread(new Runnable() {
            public void run() {
                String message;
                int colour;
                try {
                    String got;
                    OutputStream out = getContentResolver().openOutputStream(target, "wt");
                    if (out == null) throw new IOException("Δεν ανοίγει το αρχείο προορισμού.");
                    try {
                        got = Parts.join(group, new Parts.Opener() {
                            public InputStream open(Parts.Item item) throws IOException {
                                return getContentResolver().openInputStream((Uri) item.source);
                            }
                        }, out, new Parts.Progress() {
                            private int last = -1;

                            public void done(long bytes) {
                                final int now = group.bytes > 0 ? (int) (bytes * 1000 / group.bytes) : 0;
                                if (now == last) return;
                                last = now;
                                runOnUiThread(new Runnable() {
                                    public void run() {
                                        bar.setProgress(now);
                                    }
                                });
                            }
                        });
                    } finally {
                        out.close();
                    }
                    if (expected == null) {
                        message = "✓ Έτοιμο: " + group.base + "\n" + Parts.human(group.bytes) + "\nsha256: " + got;
                        colour = GREEN;
                    } else if (expected.equals(got)) {
                        message = "✓ Έτοιμο και ελεγμένο: το sha256 ταιριάζει.";
                        colour = GREEN;
                    } else {
                        message = "✗ Το sha256 ΔΕΝ ταιριάζει: κάποιο κομμάτι λείπει ή είναι χαλασμένο. Μην εμπιστευτείς το αρχείο.";
                        colour = RED;
                    }
                } catch (Exception e) {
                    try {
                        DocumentsContract.deleteDocument(getContentResolver(), target); // no half files left behind
                    } catch (Exception ignored) {
                        // some storage providers cannot delete
                    }
                    message = "✗ Δεν πέτυχε (ίσως δεν χωράει στο tablet): " + e.getMessage();
                    colour = RED;
                }
                final String text = message;
                final int shade = colour;
                runOnUiThread(new Runnable() {
                    public void run() {
                        setBusy(false);
                        say(text, shade);
                    }
                });
            }
        }).start();
    }

    private void setBusy(boolean value) {
        busy = value;
        for (Button b : buttons) if (b.isAttachedToWindow()) b.setEnabled(!value);
        if (value) getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    }

    @Override
    public void onBackPressed() {
        if (busy) moveTaskToBack(true); // keep joining
        else super.onBackPressed();
    }

    // ---------- small view helpers ----------
    private void say(String message, int colour) {
        status.setText(message);
        status.setTextColor(colour);
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private LinearLayout column() {
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.VERTICAL);
        return l;
    }

    private TextView text(String value, int size, int colour) {
        TextView t = new TextView(this);
        t.setText(value);
        t.setTextSize(size);
        t.setTextColor(colour);
        t.setPadding(0, dp(4), 0, dp(4));
        return t;
    }

    private Button button(String label, View.OnClickListener click) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setOnClickListener(click);
        buttons.add(b);
        return b;
    }

    private GradientDrawable box(int fill, int line) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(fill);
        d.setCornerRadius(dp(14));
        d.setStroke(dp(1), line);
        return d;
    }
}
