import java.util.*;

public class Main {
    // сортировка Шелла
    static void shellSort(int[] a) {
        for (int gap = a.length / 2; gap > 0; gap /= 2) {
            for (int i = gap; i < a.length; i++) {
                int tmp = a[i];
                int j = i;
                while (j >= gap && a[j - gap] > tmp) {
                    a[j] = a[j - gap];
                    j -= gap;
                }
                a[j] = tmp;
            }
        }
    }

    public static void main(String[] args) {
        Scanner sc = new Scanner(System.in);
        int n = sc.nextInt();
        int[] arr = new int[n];
        for (int i = 0; i < n; i++) arr[i] = sc.nextInt();
        int[] sorted = arr.clone();
        shellSort(sorted);
        StringBuilder sb = new StringBuilder();
        for (int x : sorted) sb.append(x).append(' ');
        System.out.println(sb.toString().trim());
        IntSummaryStatistics st = Arrays.stream(arr).summaryStatistics();
        System.out.printf("min = %d max = %d mean = %.2f%n", st.getMin(), st.getMax(), st.getAverage());
        System.out.println("unique: " + Arrays.stream(arr).distinct().count());
        System.out.println("index of max: " + Arrays.binarySearch(sorted, st.getMax()));
    }
}
