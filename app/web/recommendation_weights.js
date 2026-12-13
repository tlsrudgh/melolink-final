export default function ({ parentElement, data, setStateValue }) {
  const grid = parentElement.querySelector(".weight-grid");
  const reset = parentElement.querySelector(".weight-reset");
  const values = { ...data.weights };
  const focused = parentElement.getRootNode().activeElement;
  const focusedKey = grid.contains(focused) && focused.dataset.feature;
  const focusedControl = focusedKey && focused.dataset.control;
  const controls = new Map();
  const clamp = value => Math.min(100, Math.max(0, Math.round(value)));

  function updateDisplay() {
    const sum = Object.values(values).reduce((total, value) => total + value, 0);
    for (const [key, { knob, input, percent }] of controls) {
      const value = values[key];
      const ratio = sum ? (100 * value / sum).toFixed(1) : "0.0";
      knob.style.setProperty("--angle", (2.7 * value - 135) + "deg");
      knob.setAttribute("aria-valuenow", value);
      knob.setAttribute("aria-valuetext", `${value}, 반영 비율 ${ratio}%`);
      input.value = value;
      percent.textContent = `반영 ${ratio}%`;
    }
  }

  function commit() {
    updateDisplay();
    setStateValue("weights", { ...values });
  }

  grid.replaceChildren();
  for (const [key, label] of Object.entries(data.labels)) {
    const row = document.createElement("div");
    row.className = "weight-control";
    const title = document.createElement("span");
    title.textContent = label;
    const knob = document.createElement("div");
    knob.className = "weight-knob";
    knob.tabIndex = 0;
    knob.dataset.feature = key;
    knob.dataset.control = "knob";
    knob.setAttribute("role", "slider");
    knob.setAttribute("aria-label", label + " 가중치");
    knob.setAttribute("aria-valuemin", "0");
    knob.setAttribute("aria-valuemax", "100");

    let drag;
    knob.onpointerdown = event => {
      if (event.button !== 0) return;
      drag = { id: event.pointerId, y: event.clientY, value: values[key] };
      knob.setPointerCapture(event.pointerId);
    };
    knob.onpointermove = event => {
      if (event.pointerId !== drag?.id) return;
      values[key] = clamp(drag.value + (drag.y - event.clientY) / 2);
      updateDisplay();
    };
    knob.onpointerup = knob.onpointercancel = event => {
      if (event.pointerId !== drag?.id) return;
      drag = undefined;
      commit();
    };
    knob.onkeydown = event => {
      const steps = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1,
        PageUp: 10, PageDown: -10, Home: -100, End: 100 };
      if (!Object.hasOwn(steps, event.key)) return;
      event.preventDefault();
      values[key] = clamp(values[key] + steps[event.key]);
      commit();
    };

    const input = document.createElement("input");
    input.className = "weight-number";
    input.type = "number";
    input.dataset.feature = key;
    input.dataset.control = "input";
    input.min = "0";
    input.max = "100";
    input.step = "1";
    input.setAttribute("aria-label", label + " 가중치 숫자 입력");
    input.onchange = () => {
      if (Number.isFinite(input.valueAsNumber)) values[key] = clamp(input.valueAsNumber);
      commit();
    };

    const percent = document.createElement("span");
    percent.className = "weight-percent";
    controls.set(key, { knob, input, percent });
    row.append(title, knob, input, percent);
    grid.append(row);
  }

  reset.onclick = () => {
    Object.assign(values, data.defaults);
    commit();
  };
  updateDisplay();
  if (focusedKey) controls.get(focusedKey)?.[focusedControl]?.focus({ preventScroll: true });
}
