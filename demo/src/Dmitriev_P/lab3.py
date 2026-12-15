import sys


def read_array():
    """Чтение массива: первая строка n, вторая n чисел через пробел."""
    data = sys.stdin.read().split()
    n = int(data[0])
    return [int(x) for x in data[1:n + 1]]


def print_array(arr):
    print(" ".join(str(x) for x in arr))


class ArrayTools:
    # вспомогательный класс для работы с массивом
    def __init__(self, values):
        self.values = values

    def quick_sort(self):
        def qs(items):
            if len(items) < 2:
                return items
            pivot = items[len(items) // 2]
            less = [v for v in items if v < pivot]
            equal = [v for v in items if v == pivot]
            greater = [v for v in items if v > pivot]
            return qs(less) + equal + qs(greater)
        return qs(self.values)

    def find(self, sorted_values, target):
        lo, hi = 0, len(sorted_values)
        while lo < hi:
            m = (lo + hi) // 2
            if sorted_values[m] < target:
                lo = m + 1
            else:
                hi = m
        if lo < len(sorted_values) and sorted_values[lo] == target:
            return lo
        return -1

    def describe(self):
        ordered = sorted(self.values)
        return {
            "min": ordered[0],
            "max": ordered[-1],
            "mean": sum(ordered) / len(ordered),
            "unique": len(dict.fromkeys(ordered)),
        }


tools = ArrayTools(read_array())
result = tools.quick_sort()
print_array(result)
info = tools.describe()
print("min =", info["min"], "max =", info["max"], "mean =", round(info["mean"], 2))
print("unique:", info["unique"])
print("max position:", tools.find(result, info["max"]))
