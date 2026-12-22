({ title, message, buttons }) => {
  const previous = document.getElementById("study-panel");
  previous?.observer.disconnect();
  previous?.remove();
  const panel = document.createElement("aside");
  panel.id = "study-panel";
  panel.setAttribute("aria-label", "Подсказка для проверки");
  panel.innerHTML = `
    <style>
      #study-panel {position:sticky;top:0;z-index:1100;color:white;background:#172d50;
        box-shadow:0 4px 16px #10295124;border-bottom:4px solid #36b4dd}
      #study-panel .study-inner {display:flex;align-items:center;gap:16px;flex-wrap:wrap;
        width:min(1240px,89%);margin:auto;padding:15px 0}
      #study-panel .study-copy {flex:1 1 430px;font:600 16px/1.5 Manrope,Arial,sans-serif}
      #study-panel strong {display:block;font-size:13px;color:#9de1ff;margin-bottom:4px}
      #study-panel button {border-radius:10px;border:1px solid #92d6ff;background:transparent;
        padding:10px 16px;font-weight:750;color:#fff}
      #study-panel button:first-of-type {background:#fff;color:#142d54}
      #study-panel button:focus-visible {outline:3px solid #ffd365;outline-offset:4px}
      html {scroll-padding-top:calc(var(--study-height,0px) + 12px)}
      #study-panel ~ main .selection {top:calc(var(--study-height,0px) + 12px)}
      @media(max-width:800px),(max-height:620px) {
        #study-panel .study-inner {gap:8px;width:92%;padding:10px 0}
        #study-panel .study-copy {flex-basis:100%;min-width:0;font-size:14px;overflow-wrap:anywhere}
        #study-panel strong {font-size:12px}
        #study-panel button {font-size:14px;flex:1;padding:7px 10px}
      }
      @media(max-height:460px) {
        #study-panel {max-height:44vh;overflow:auto}
        #study-panel ~ main .selection {position:static}
      }
    </style>
    <div class="study-inner">
      <div class="study-copy"><strong></strong><span aria-live="polite"></span></div>
    </div>`;
  panel.querySelector("strong").textContent = title;
  panel.querySelector("span").textContent = message;
  for (const [index, label] of buttons.entries()) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = label;
    button.addEventListener("click", () => {
      panel.dataset.answer = String(index);
      for (const item of panel.querySelectorAll("button")) item.disabled = true;
    });
    panel.querySelector(".study-inner").append(button);
  }
  document.body.prepend(panel);
  panel.observer = new ResizeObserver(() => {
    document.documentElement.style.setProperty("--study-height", panel.offsetHeight + "px");
  });
  panel.observer.observe(panel);
}
