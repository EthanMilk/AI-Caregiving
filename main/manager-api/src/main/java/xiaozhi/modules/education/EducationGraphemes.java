package xiaozhi.modules.education;

import java.util.*;
import java.util.regex.Pattern;

/** Locate only explicitly curated groups, including a_e; never invent phonics for unknown words. */
final class EducationGraphemes {
    private EducationGraphemes() { }
    static List<List<Integer>> positions(String word,List<String> groups){
        var positions=new ArrayList<List<Integer>>();var used=new HashSet<Integer>();
        for(String group:groups){
            if(!group.matches("[a-z]+(?:_[a-z]+)*"))return List.of();
            String expression=String.join(".*?",Arrays.stream(group.split("_")).map(Pattern::quote).toList());
            var match=Pattern.compile(expression).matcher(word);List<Integer> found=null;
            while(match.find()){
                var indices=new ArrayList<Integer>();int at=match.start();
                for(String piece:group.split("_")){
                    at=word.indexOf(piece,at);if(at<0)break;
                    for(int n=0;n<piece.length();n++)indices.add(at+n);at+=piece.length();
                }
                if(indices.size()==group.replace("_","").length()&&Collections.disjoint(indices,used)){found=indices;break;}
            }
            if(found==null)return List.of();
            positions.add(found);used.addAll(found);
        }
        return positions;
    }
}
