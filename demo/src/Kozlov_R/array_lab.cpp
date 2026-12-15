#include <algorithm>
#include <iostream>
#include <numeric>
#include <unordered_set>
#include <vector>

// Решение через стандартную библиотеку
struct Stats {
    int mn;
    int mx;
    double mean;
};

Stats computeStats(const std::vector<int>& values) {
    auto [lo, hi] = std::minmax_element(values.begin(), values.end());
    double mean = std::accumulate(values.begin(), values.end(), 0.0) / values.size();
    return {*lo, *hi, mean};
}

void selectionSort(std::vector<int>& values) {
    for (size_t i = 0; i < values.size(); ++i) {
        size_t best = i;
        for (size_t j = i + 1; j < values.size(); ++j)
            if (values[j] < values[best]) best = j;
        std::swap(values[i], values[best]);
    }
}

int main() {
    size_t n;
    std::cin >> n;
    std::vector<int> values(n);
    for (auto& v : values) std::cin >> v;
    std::vector<int> ordered(values);
    selectionSort(ordered);
    for (int v : ordered) std::cout << v << ' ';
    std::cout << '\n';
    Stats s = computeStats(values);
    std::cout << "min = " << s.mn << " max = " << s.mx << " mean = " << s.mean << '\n';
    std::unordered_set<int> uniq(values.begin(), values.end());
    std::cout << "unique: " << uniq.size() << '\n';
    auto it = std::lower_bound(ordered.begin(), ordered.end(), s.mx);
    std::cout << "index of max: " << (it - ordered.begin()) << '\n';
    return 0;
}
