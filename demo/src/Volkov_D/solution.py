import sys
from bisect import bisect_left


def read_array():
    """Чтение массива: первая строка n, вторая n чисел через пробел."""
    data = sys.stdin.read().split()
    n = int(data[0])
    return [int(x) for x in data[1:n + 1]]


def print_array(arr):
    print(" ".join(str(x) for x in arr))


def merge_sort(a):
    """Сортировка слиянием, рекурсивная."""
    if len(a) <= 1:
        return list(a)
    half = len(a) // 2
    left = merge_sort(a[:half])
    right = merge_sort(a[half:])
    merged = []
    i = j = 0
    while i < len(left) and j < len(right):
        if left[i] <= right[j]:
            merged.append(left[i])
            i += 1
        else:
            merged.append(right[j])
            j += 1
    merged.extend(left[i:])
    merged.extend(right[j:])
    return merged


def search(a, x):
    pos = bisect_left(a, x)
    return pos if pos < len(a) and a[pos] == x else -1


def main():
    numbers = read_array()
    ordered = merge_sort(numbers)
    print_array(ordered)
    print(f"min = {min(numbers)} max = {max(numbers)} mean = {sum(numbers) / len(numbers):.2f}")
    print("unique:", len(set(numbers)))
    print("index of max:", search(ordered, max(numbers)))


main()
