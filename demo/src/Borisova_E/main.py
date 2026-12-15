import sys


def read_array():
    """Чтение массива: первая строка n, вторая n чисел через пробел."""
    data = sys.stdin.read().split()
    n = int(data[0])
    return [int(x) for x in data[1:n + 1]]


def print_array(arr):
    print(" ".join(str(x) for x in arr))


def calc_stats(numbers):
    # находим минимум, максимум и среднее за один проход
    s = 0
    mn = numbers[0]
    mx = numbers[0]
    for item in numbers:
        s += item
        if item < mn:
            mn = item
        if item > mx:
            mx = item
    average = s / len(numbers)
    return mn, mx, average


def find_index(sorted_list, x):
    # бинарный поиск по отсортированному списку
    lo, hi = 0, len(sorted_list) - 1
    while lo <= hi:
        middle = (lo + hi) // 2
        if sorted_list[middle] == x:
            return middle
        if sorted_list[middle] < x:
            lo = middle + 1
        else:
            hi = middle - 1
    return -1


def number_of_distinct(numbers):
    used = set()
    for item in numbers:
        used.add(item)
    return len(used)


def my_sort(numbers):
    # сортировка методом вставок
    res = numbers[:]
    for k in range(1, len(res)):
        cur = res[k]
        p = k - 1
        while p >= 0 and res[p] > cur:
            res[p + 1] = res[p]
            p -= 1
        res[p + 1] = cur
    return res


if __name__ == "__main__":
    arr = read_array()
    srt = my_sort(arr)
    print_array(srt)
    a, b, c = calc_stats(arr)
    print("min =", a, "max =", b, "mean =", round(c, 2))
    print("unique:", number_of_distinct(arr))
    print("index of max:", find_index(srt, b))
