export default function ({parentElement, data, setTriggerValue}) {
  const list = parentElement.querySelector(".songs");
  const order = data.map(song => song.id);
  const playableCount = data.filter(song => !song.invalid).length;
  let dragged;
  function action(type, id, target) {
    setTriggerValue("action", {type, id, target, order});
  }
  list.replaceChildren();
  data.forEach(({id, label, invalid}, index) => {
    const row = document.createElement("div");
    row.className = "song";
    const handle = document.createElement("b");
    handle.className = "handle";
    handle.textContent = "⠿";
    handle.title = "끌어서 순서 변경";
    handle.draggable = !invalid;
    handle.hidden = !!invalid;
    handle.ondragstart = event => {
      dragged = id;
      event.dataTransfer.setData("text/plain", id);
      event.dataTransfer.effectAllowed = "move";
    };
    handle.ondragend = () => { dragged = null; };
    row.ondragover = event => {
      if (!invalid && dragged && dragged !== id) { event.preventDefault(); row.classList.add("target"); }
    };
    row.ondragleave = () => row.classList.remove("target");
    row.ondrop = event => {
      event.preventDefault();
      row.classList.remove("target");
      if (!invalid && dragged && dragged !== id) action("move", dragged, id);
    };
    const name = document.createElement("span");
    name.textContent = (index + 1) + ". " + label;
    row.append(handle, name);
    function button(text, title, disabled, click) {
      const b = document.createElement("button");
      b.type = "button"; b.textContent = text; b.title = title;
      b.setAttribute("aria-label", label + " " + title);
      b.disabled = disabled; b.onclick = click; row.append(b);
    }
    button("↑", "위로", invalid || index === 0, () => action("move", id, order[index - 1]));
    button("↓", "아래로", invalid || index === playableCount - 1, () => action("move", id, order[index + 1]));
    button("삭제", "목록에서 삭제", false, () => action("remove", id));
    list.append(row);
  });
}
