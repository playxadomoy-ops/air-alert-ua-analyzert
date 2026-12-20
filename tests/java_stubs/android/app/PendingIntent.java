package android.app;
public class PendingIntent {
    public static final int FLAG_UPDATE_CURRENT = 0x08000000, FLAG_IMMUTABLE = 0x04000000;
    public static PendingIntent getActivity(android.content.Context c, int code, android.content.Intent i, int f) { return new PendingIntent(); }
}
