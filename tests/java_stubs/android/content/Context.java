package android.content;
public class Context {
    public static final String NOTIFICATION_SERVICE = "notification";
    public static android.app.NotificationManager manager = new android.app.NotificationManager();
    public Object getSystemService(String name) { return NOTIFICATION_SERVICE.equals(name) ? manager : null; }
    public String getPackageName() { return "com.example.airalert"; }
    public android.content.pm.ApplicationInfo getApplicationInfo() { return new android.content.pm.ApplicationInfo(); }
    public android.content.pm.PackageManager getPackageManager() { return new android.content.pm.PackageManager(); }
}
