package xiaozhi.modules.education;

import java.util.List;
import java.util.Locale;
import java.text.Normalizer;

/** Bounded lexical keys, separate from screen width and acoustic short-word hints. */
public final class EducationWords {
    private EducationWords() { }
    public static String normalize(String value) {
        return value==null ? "" : value.strip().toLowerCase(Locale.ROOT).replace('’','\'').replace('‐','-')
            .replace('‑','-').replaceAll("\\s+"," ");
    }
    public static boolean valid(String value) {
        String word=normalize(value);
        return word.length()<=64 && word.matches("[a-z]+(?:['-][a-z]+)*(?: [a-z]+(?:['-][a-z]+)*)*")
            && word.chars().filter(c -> c>='a' && c<='z').count()<=32;
    }
    public static String lookupKey(String value) {
        String key=normalize(Normalizer.normalize(value==null?"":value,Normalizer.Form.NFKC));
        return key.equals("a.m")||key.equals("p.m")?key+".":key;
    }
    public static boolean timeAbbreviation(String key){return "a.m.".equals(key)||"p.m.".equals(key);}
    public static boolean lookupValid(String value) {
        String key=lookupKey(value);
        return timeAbbreviation(key)||key.length()<=64 && key.matches("[\\p{IsLatin}0-9]+(?:[' -][\\p{IsLatin}0-9]+)*")
            && key.codePoints().anyMatch(c->Character.UnicodeScript.of(c)==Character.UnicodeScript.LATIN)
            && key.codePoints().filter(Character::isLetterOrDigit).count()<=32;
    }
    public static boolean single(String value) {
        return valid(value) && !normalize(value).contains(" ");
    }
    public static String audioToken(char value) {
        return value=='\'' ? "apostrophe" : value=='-' ? "hyphen" : value==' ' ? "space" : String.valueOf(value);
    }
    public static List<String> spelling(String word) {
        return normalize(word).chars().mapToObj(c -> c==' ' ? "空格" : c=='\'' ? "’" : String.valueOf((char)c).toUpperCase(Locale.ROOT)).toList();
    }
}
