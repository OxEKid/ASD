import sys


def read_array():
    """Чтение массива: первая строка n, вторая n чисел через пробел."""
    data = sys.stdin.read().split()
    n = int(data[0])
    return [int(x) for x in data[1:n + 1]]


def print_array(arr):
    print(" ".join(str(x) for x in arr))
