import requests

API_URL = "http://127.0.0.1:8000/api/v1/algorithms/sort-strings"


def main() -> None:
    print("Введите строки для сортировки (по одной в строке).")
    print("Для завершения ввода оставьте строку пустой и нажмите Enter:")

    items: list[str] = []
    while True:
        line = input(f"Элемент [{len(items)}]: ")
        if line == "":
            break
        items.append(line)

    try:
        response = requests.post(API_URL, json={"items": items}, timeout=5)
        body = response.json()

        if response.status_code == 200:
            sorted_items = body["data"]["sortedItems"]
            print("\n[КЛИЕНТ] Отсортированный вектор строк от сервера:")
            for idx, item in enumerate(sorted_items):
                print(f"  {idx}: {item}")
        else:
            err = body.get("error", {})
            print(f"\n[КЛИЕНТ] Ошибка {response.status_code} ({err.get('code')}): {err.get('message')}")
            for detail in err.get("details", []):
                print(f"  - {detail}")
    except requests.RequestException as exc:
        print(f"\n[КЛИЕНТ] Не удалось подключиться к серверу: {exc}")


if __name__ == "__main__":
    main()