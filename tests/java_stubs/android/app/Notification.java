package android.app;
public class Notification {
    public String title, text, channel;
    public static class Builder {
        private final Notification n = new Notification();
        public Builder(android.content.Context c) {}
        public Builder(android.content.Context c, String channel) { n.channel = channel; }
        public Builder setSmallIcon(int i) { return this; }
        public Builder setContentTitle(CharSequence t) { n.title = t.toString(); return this; }
        public Builder setContentText(CharSequence t) { n.text = t.toString(); return this; }
        public Builder setCategory(String c) { return this; }
        public Builder setAutoCancel(boolean a) { return this; }
        public Builder setContentIntent(PendingIntent p) { return this; }
        public Notification build() { return n; }
    }
}
