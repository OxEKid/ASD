import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;

public class ArrayLab {
    private final List<Integer> items = new ArrayList<>();

    void read() throws IOException {
        BufferedReader in = new BufferedReader(new InputStreamReader(System.in));
        int n = Integer.parseInt(in.readLine().trim());
        String[] parts = in.readLine().trim().split("\\s+");
        for (int i = 0; i < n; i++) items.add(Integer.parseInt(parts[i]));
    }

    List<Integer> heapSorted() {
        java.util.PriorityQueue<Integer> heap = new java.util.PriorityQueue<>(items);
        List<Integer> out = new ArrayList<>();
        while (!heap.isEmpty()) out.add(heap.poll());
        return out;
    }

    int indexOf(List<Integer> sorted, int value) {
        int a = 0, b = sorted.size() - 1, res = -1;
        while (a <= b) {
            int c = (a + b) >>> 1;
            if (sorted.get(c) >= value) { res = c; b = c - 1; } else a = c + 1;
        }
        return res != -1 && sorted.get(res) == value ? res : -1;
    }

    public static void main(String[] args) throws IOException {
        ArrayLab lab = new ArrayLab();
        lab.read();
        List<Integer> s = lab.heapSorted();
        System.out.println(s.toString().replaceAll("[\\[\\],]", ""));
        double mean = lab.items.stream().mapToInt(Integer::intValue).average().orElse(0);
        int max = s.get(s.size() - 1);
        System.out.println("min = " + s.get(0) + " max = " + max + " mean = " + String.format("%.2f", mean));
        System.out.println("unique: " + new HashSet<>(lab.items).size());
        System.out.println("index of max: " + lab.indexOf(s, max));
    }
}
