(() => {
  const button = document.getElementById("save-scores");
  const status = document.getElementById("score-status");
  const marks = document.getElementById("marks");
  function message(text, error = false) {
    status.setAttribute("role", error ? "alert" : "status");
    status.textContent = text;
  }
  marks.addEventListener("input", () => message("Есть несохранённые изменения. Пустые поля пропускаются."));
  button.addEventListener("click", async () => {
    const fields = Array.from(marks.querySelectorAll("input[name=points]"));
    const changed = fields.filter(f => f.value !== "" && f.value !== f.defaultValue);
    if (!changed.length) {
      message("Нет новых баллов. Чтобы удалить решение, нажмите «Сбросить» в строке студента.");
      return;
    }
    const invalid = changed.find(f => !f.reportValidity());
    if (invalid) {
      message(invalid.form.elements.student.value + " — введите целое число от 0 до " + invalid.dataset.maximum + ".", true);
      return;
    }
    const rows = changed.map(f => ({student: f.form.elements.student.value, points: f.value}));
    const table = marks.querySelector("table");
    button.disabled = table.inert = true;
    message("Сохраняем оценки…");
    try {
      const response = await fetch("/check/{{ c.id }}/scores", {
        method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(rows)
      });
      const result = await response.json();
      if (!response.ok) {
        const reason = typeof result.detail === "string" ? result.detail : "Проверьте значения в строках.";
        message("Оценки не сохранены. " + reason, true);
        return;
      }
      if (result.saved !== rows.length) throw new Error();
      for (const field of changed) {
        const cell = field.closest(".decision");
        field.defaultValue = field.value = String(BigInt(field.value));
        cell.querySelector("strong").textContent = "Зачтено · " + field.value + "/" + field.dataset.maximum;
        cell.querySelector("[value=reset]").hidden = false;
      }
      for (const field of fields) {
        if (!field.value) field.value = field.defaultValue;
      }
      message("Оценки сохранены. Обновлено строк — " + result.saved + ".");
    } catch {
      message("Нет подтверждения от сервера. Проверьте ведомость перед повторной отправкой.", true);
    } finally {
      button.disabled = table.inert = false;
    }
  });
})();
