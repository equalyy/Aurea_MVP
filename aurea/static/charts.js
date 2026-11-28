// Отрисовка трёх графиков Aurea через локальную библиотеку Chart.js.
// Шаблон поставляет JSON с рассчитанными на сервере значениями и точными денежными подписями.

(() => {
  // Если библиотека не загрузилась, остаются таблицы и список категорий из HTML.
  const Chart = window.Chart;
  if (!Chart) return;

  // Цвета совпадают с CSS, а анимация учитывает системную настройку снижения движения.
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const gold = "#edc77c";
  const blue = "#8aa6c5";
  const categoryColors = [gold, blue, "#83b394", "#ba8aaf", "#d99975", "#a9a1d0", "#947d62"];
  const axisMoney = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });

  // Общие параметры подгоняют график под контейнер и сохраняют единое оформление.
  const base = {
    responsive: true,
    maintainAspectRatio: false,
    animation: reducedMotion ? false : { duration: 280 },
    color: "#aaa49a",
    font: { family: "Manrope, system-ui, sans-serif", size: 11, weight: 650 },
  };

  // Поведение графиков по месяцам общее. Наведение показывает сумму, нажатие открывает нужный месяц.
  function monthOptions(points, label, stacked = false) {
    return {
      ...base,
      interaction: { mode: "index", intersect: false },
      onHover(event, elements, chart) {
        chart.canvas.style.cursor = elements.length ? "pointer" : "default";
      },
      onClick(event, elements) {
        const point = points[elements[0]?.index];
        if (point) window.location.assign(point.url);
      },
      scales: {
        x: {
          stacked,
          grid: { display: false },
          border: { color: "#3a352d" },
          ticks: { color: base.color, maxRotation: 0, autoSkip: true },
        },
        y: {
          stacked,
          beginAtZero: true,
          border: { display: false, dash: [3, 4] },
          grid: { color: "#3a352d", drawTicks: false },
          ticks: { color: base.color, maxTicksLimit: 5, padding: 8, callback: value => axisMoney.format(value) },
          title: { display: true, text: "₽", color: base.color, padding: 2 },
        },
      },
      plugins: {
        legend: { display: false },
        // Точные подписи берём из данных сервера, включая форматирование копеек.
        tooltip: {
          backgroundColor: "#26231d",
          borderColor: "#5a482e",
          borderWidth: 1,
          titleColor: "#f4f1ea",
          bodyColor: "#f4f1ea",
          padding: 11,
          callbacks: {
            title: items => points[items[0].dataIndex].label,
            label,
          },
        },
      },
    };
  }

  // Линия показывает фактические оплаты. Изначально видны шесть последних месяцев.
  function history(widget, canvas, allPoints) {
    const visible = allPoints.slice(-6);
    const dataset = {
      label: "Оплачено",
      data: visible.map(point => point.amount / 100),
      borderColor: gold,
      backgroundColor(context) {
        const { ctx, chartArea } = context.chart;
        if (!chartArea) return "rgba(237, 199, 124, 0.12)";
        const gradient = ctx.createLinearGradient(0, chartArea.top, 0, chartArea.bottom);
        gradient.addColorStop(0, "rgba(237, 199, 124, 0.28)");
        gradient.addColorStop(1, "rgba(237, 199, 124, 0.02)");
        return gradient;
      },
      pointBackgroundColor: context => visible[context.dataIndex]?.current ? gold : "#1a1a19",
      pointRadius: context => visible[context.dataIndex]?.current ? 5 : 3,
      pointHoverRadius: 6,
      borderWidth: 2,
      tension: 0.29,
      fill: "start",
    };
    const chart = new Chart(canvas, {
      type: "line",
      data: { labels: visible.map(point => point.short), datasets: [dataset] },
      options: monthOptions(visible, item => visible[item.dataIndex].formatted),
    });
    // Переключатель берёт нужный конец загруженной истории и обновляет график без запроса к серверу.
    const controls = widget.querySelector(".chart-period");
    controls.hidden = false;
    for (const button of controls.querySelectorAll("button")) {
      button.addEventListener("click", () => {
        const points = allPoints.slice(-Number(button.dataset.monthCount));
        visible.splice(0, visible.length, ...points);
        chart.data.labels = points.map(point => point.short);
        chart.data.datasets[0].data = points.map(point => point.amount / 100);
        for (const option of controls.querySelectorAll("button")) {
          option.setAttribute("aria-pressed", String(option === button));
        }
        chart.update();
      });
    }
  }

  // Две серии образуют общий столбец месяца. Суммы месячных и годовых платежей можно показывать отдельно.
  function forecast(widget, canvas, points) {
    const kinds = [
      { field: "monthly", formatted: "month_formatted", label: "Месячные", color: gold },
      { field: "yearly", formatted: "year_formatted", label: "Годовые", color: blue },
    ];
    const chart = new Chart(canvas, {
      type: "bar",
      data: {
        labels: points.map(point => point.short),
        datasets: kinds.map(kind => ({
          label: kind.label,
          data: points.map(point => point[kind.field] / 100),
          backgroundColor: kind.color,
          hoverBackgroundColor: kind.field === "monthly" ? "#ffdfa2" : "#b2c9e4",
          maxBarThickness: 47,
          borderRadius: 5,
        })),
      },
      options: monthOptions(points, item => {
        const kind = kinds[item.datasetIndex];
        return `${kind.label}: ${points[item.dataIndex][kind.formatted]}`;
      }, true),
    });
    // Легенда управляет видимостью серий и сообщает о состоянии через aria-pressed.
    const controls = widget.querySelector(".chart-series");
    controls.hidden = false;
    for (const button of controls.querySelectorAll("button")) {
      button.addEventListener("click", () => {
        const index = Number(button.dataset.series);
        const visible = !chart.isDatasetVisible(index);
        chart.setDatasetVisibility(index, visible);
        button.setAttribute("aria-pressed", String(visible));
        chart.update();
      });
    }
  }

  // Кольцо отображает состав расходов, а легенда с суммами даёт те же действия с клавиатуры.
  function categories(widget, canvas, points) {
    let selected = -1;
    const center = widget.querySelector(".category-center");
    const label = center.querySelector("span");
    const amount = center.querySelector("strong");
    const buttons = Array.from(widget.querySelectorAll("[data-category]"));
    const chart = new Chart(canvas, {
      type: "doughnut",
      data: {
        labels: points.map(point => point.label),
        datasets: [{
          data: points.map(point => point.amount),
          backgroundColor: context => selected < 0 || context.dataIndex === selected
            ? categoryColors[context.dataIndex] : `${categoryColors[context.dataIndex]}55`,
          hoverBackgroundColor: context => categoryColors[context.dataIndex],
          borderWidth: 2,
          borderColor: "#1a1a19",
          hoverOffset: 5,
          spacing: 2,
        }],
      },
      options: {
        ...base,
        cutout: "73%",
        layout: { padding: 8 },
        onHover(event, elements, instance) {
          instance.canvas.style.cursor = elements.length ? "pointer" : "default";
        },
        onClick(event, elements) {
          if (elements.length) select(elements[0].index);
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label({ dataIndex }) {
                const point = points[dataIndex];
                return `${point.formatted}  ·  ${point.share}`;
              },
            },
          },
        },
      },
    });

    // Повторное нажатие снимает выделение. В центре снова показывается сумма всех категорий.
    function select(index) {
      selected = selected === index ? -1 : index;
      label.textContent = points[selected]?.label ?? "Всего";
      amount.textContent = points[selected]?.formatted ?? widget.dataset.total;
      buttons.forEach((button, position) => button.setAttribute("aria-pressed", String(position === selected)));
      chart.update();
    }

    buttons.forEach((button, index) => {
      button.disabled = false;
      button.addEventListener("click", () => select(index));
    });
  }

  // Тип графика определяется атрибутом data-chart.
  // Таблица сворачивается только после успешного создания графика.
  const mounts = { history, forecast, categories };
  for (const widget of document.querySelectorAll("[data-chart]")) {
    const host = widget.querySelector(".category-visual, .canvas-box");
    host.hidden = false;
    try {
      const points = JSON.parse(widget.querySelector('script[type="application/json"]').textContent);
      mounts[widget.dataset.chart](widget, host.querySelector("canvas"), points);
      widget.querySelector(".chart-data")?.removeAttribute("open");
    } catch (error) {
      host.hidden = true;
      console.error("Aurea: chart", error);
    }
  }
})();
