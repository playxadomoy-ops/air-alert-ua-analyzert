package android.app;
public class NotificationChannel {
    public final String id;
    public NotificationChannel(String id, CharSequence name, int importance) { this.id = id; }
    public void setDescription(String d) {}
    public void enableVibration(boolean v) {}
    public void setVibrationPattern(long[] p) {}
    public void setSound(android.net.Uri u, android.media.AudioAttributes a) {}
    public void setBypassDnd(boolean b) {}
}
