package android.app;
public class NotificationManager {
    public int posted = 0;
    public String lastTitle, lastText, lastChannel;
    private final java.util.Set<String> channels = new java.util.HashSet<>();
    public boolean areNotificationsEnabled() { return true; }
    public boolean isNotificationPolicyAccessGranted() { return true; }
    public void createNotificationChannel(NotificationChannel c) { channels.add(c.id); }
    public void notify(int id, Notification n) {
        if (!channels.contains(n.channel)) throw new IllegalStateException("no channel");
        posted++; lastTitle = n.title; lastText = n.text; lastChannel = n.channel;
    }
}
