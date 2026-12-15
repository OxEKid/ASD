#include <iostream>
#include <vector>
#include <set>
using namespace std;

int distinct(const vector<int>& v) {
    set<int> st(v.begin(), v.end());
    return st.size();
}

double meanValue(const vector<int>& v) {
    long long total = 0;
    for (int e : v) total += e;
    return (double)total / v.size();
}

/* Поиск элемента делением пополам */
int findPos(const vector<int>& v, int key) {
    int lo = 0, hi = v.size() - 1;
    while (lo <= hi) {
        int m = lo + (hi - lo) / 2;
        if (v[m] == key) return m;
        if (v[m] < key) lo = m + 1;
        else hi = m - 1;
    }
    return -1;
}

void sortArray(vector<int>& v) {
    int size = v.size();
    for (int p = 0; p < size - 1; p++) {
        bool changed = false;
        for (int q = 0; q < size - p - 1; q++) {
            if (v[q] > v[q + 1]) {
                int tmp = v[q];
                v[q] = v[q + 1];
                v[q + 1] = tmp;
                changed = true;
            }
        }
        if (!changed) break;
    }
}

int main() {
    int count;
    cin >> count;
    vector<int> data(count);
    for (int k = 0; k < count; k++) cin >> data[k];
    vector<int> sorted = data;
    sortArray(sorted);
    for (int e : sorted) cout << e << " ";
    cout << endl;
    cout << "min = " << sorted[0] << " max = " << sorted[count - 1] << " mean = " << meanValue(data) << endl;
    cout << "unique: " << distinct(data) << endl;
    cout << "index of max: " << findPos(sorted, sorted[count - 1]) << endl;
    return 0;
}
