import sys


def read_array():
    """Чтение массива: первая строка n, вторая n чисел через пробел."""
    data = sys.stdin.read().split()
    n = int(data[0])
    return [int(x) for x in data[1:n + 1]]


def print_array(arr):
    print(" ".join(str(x) for x in arr))


def insertion_sort(arr):
    # сортировка вставками
    result = arr[:]
    for i in range(1, len(result)):
        key = result[i]
        j = i - 1
        while j >= 0 and result[j] > key:
            result[j + 1] = result[j]
            j -= 1
        result[j + 1] = key
    return result


def binary_search(arr, target):
    left, right = 0, len(arr) - 1
    while left <= right:
        mid = (left + right) // 2
        if arr[mid] == target:
            return mid
        if arr[mid] < target:
            left = mid + 1
        else:
            right = mid - 1
    return -1


def statistics(arr):
    total = 0
    minimum = arr[0]
    maximum = arr[0]
    for value in arr:
        total += value
        if value < minimum:
            minimum = value
        if value > maximum:
            maximum = value
    mean = total / len(arr)
    return minimum, maximum, mean


def count_unique(arr):
    seen = set()
    for value in arr:
        seen.add(value)
    return len(seen)


if __name__ == "__main__":
    a = read_array()
    s = insertion_sort(a)
    print_array(s)
    lo, hi, avg = statistics(a)
    print("min =", lo, "max =", hi, "mean =", round(avg, 2))
    print("unique:", count_unique(a))
    print("index of max:", binary_search(s, hi))
