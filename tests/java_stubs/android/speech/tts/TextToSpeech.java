package android.speech.tts;
public class TextToSpeech {
    public static String lastSpoken = "";
    public interface OnInitListener { void onInit(int status); }
    public TextToSpeech(android.content.Context c, OnInitListener l) {}
    public TextToSpeech(android.content.Context c, OnInitListener l, String engine) {}
    public int playSilentUtterance(long ms, int mode, String id) { return 0; }
    public int setLanguage(java.util.Locale l) { return 0; }
    public int setAudioAttributes(android.media.AudioAttributes a) { return 0; }
    public int speak(CharSequence t, int mode, android.os.Bundle p, String id) { lastSpoken = t.toString(); return 0; }
    public int speak(String t, int mode, java.util.HashMap<String, String> p) { return -1; }
    public boolean isSpeaking() { return !lastSpoken.isEmpty(); }
    public void shutdown() {}
}
