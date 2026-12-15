#include <iostream>
#include <vector>
#include <set>
using namespace std;

// пузырьковая сортировка с флагом
void bubbleSort(vector<int>& a) {
    int n = a.size();
    for (int i = 0; i < n - 1; i++) {
        bool swapped = false;
        for (int j = 0; j < n - i - 1; j++) {
            if (a[j] > a[j + 1]) {
                int t = a[j];
                a[j] = a[j + 1];
                a[j + 1] = t;
                swapped = true;
            }
        }
        if (!swapped) break;
    }
}

int binarySearch(const vector<int>& a, int target) {
    int left = 0, right = a.size() - 1;
    while (left <= right) {
        int mid = left + (right - left) / 2;
        if (a[mid] == target) return mid;
        if (a[mid] < target) left = mid + 1;
        else right = mid - 1;
    }
    return -1;
}

double average(const vector<int>& a) {
    long long sum = 0;
    for (int x : a) sum += x;
    return (double)sum / a.size();
}

int countUnique(const vector<int>& a) {
    set<int> s(a.begin(), a.end());
    return s.size();
}

int main() {
    int n;
    cin >> n;
    vector<int> a(n);
    for (int i = 0; i < n; i++) cin >> a[i];
    vector<int> b = a;
    bubbleSort(b);
    for (int x : b) cout << x << " ";
    cout << endl;
    cout << "min = " << b[0] << " max = " << b[n - 1] << " mean = " << average(a) << endl;
    cout << "unique: " << countUnique(a) << endl;
    cout << "index of max: " << binarySearch(b, b[n - 1]) << endl;
    return 0;
}
