package dev.geckowebview.provider;

import android.graphics.Bitmap;
import android.webkit.WebBackForwardList;
import android.webkit.WebHistoryItem;

/** Immutable copy of the last parent-process session history publication. */
final class HistorySnapshot extends WebBackForwardList {
    private final int index;
    private final Item[] items;

    HistorySnapshot(int index, Item[] items) {
        this.items = items.clone();
        this.index = index >= 0 && index < items.length ? index : -1;
    }

    static HistorySnapshot empty() { return new HistorySnapshot(-1, new Item[0]); }
    HistorySnapshot copy() { return new HistorySnapshot(index, items); }
    HistorySnapshot currentOnly() {
        return index == -1 ? empty() : new HistorySnapshot(0, new Item[] { items[index] });
    }
    Bitmap findFavicon(String entryId, String url) {
        if (entryId == null || url == null) return null;
        for (Item item : items) {
            if (entryId.equals(item.entryId()) && url.equals(item.getUrl())) return item.getFavicon();
        }
        return null;
    }
    @Override public WebHistoryItem getCurrentItem() { return getItemAtIndex(index); }
    @Override public int getCurrentIndex() { return index; }
    @Override public WebHistoryItem getItemAtIndex(int position) {
        return position >= 0 && position < items.length ? items[position] : null;
    }
    @Override public int getSize() { return items.length; }
    @Override protected WebBackForwardList clone() { return copy(); }

    static final class Item extends WebHistoryItem {
        private final String entryId, url, originalUrl, title;
        private final Bitmap favicon;
        Item(String url, String originalUrl, String title) {
            this(null, url, originalUrl, title, null);
        }
        Item(String entryId, String url, String originalUrl, String title, Bitmap favicon) {
            this.entryId = entryId; this.url = url; this.originalUrl = originalUrl;
            this.title = title; this.favicon = favicon;
        }
        String entryId() { return entryId; }
        Item withFavicon(Bitmap value) { return new Item(entryId, url, originalUrl, title, value); }
        @Override public String getUrl() { return url; }
        @Override public String getOriginalUrl() { return originalUrl; }
        @Override public String getTitle() { return title; }
        @Override public Bitmap getFavicon() { return favicon; }
        @Override protected WebHistoryItem clone() { return new Item(entryId, url, originalUrl, title, favicon); }
    }
}
