(() => {
  const session = window.FADA_SESSION;
  if (!session?.userId) return;
  document.title="Hệ thống nội bộ Fada";
  if (session.staff) {
    document.documentElement.dataset.fadaStaff="1";
    localStorage.setItem("goclaw:auth", JSON.stringify({state:{
      token:"fada-session",userId:session.userId,senderID:"",
    },version:0}));
    localStorage.setItem("goclaw:tenant_id","fada");
    localStorage.removeItem("goclaw:tenant_hint");
    localStorage.setItem(`goclaw:setup_skipped:${session.tenantId}:${session.userId}`,"1");
  } else {
    try {
      if (JSON.parse(localStorage.getItem("goclaw:auth"))?.state?.token === "fada-session") {
        localStorage.removeItem("goclaw:auth");
        localStorage.removeItem("goclaw:tenant_id");
      }
    } catch { localStorage.removeItem("goclaw:auth"); }
  }

  let queued=false;
  function render() {
    queued=false;
    for (const img of document.querySelectorAll('img[src="/goclaw-icon.svg"],img[src="/brand/logo.png"]')) {
      if (img.dataset.fadaBrand) continue;
      img.dataset.fadaBrand="1";
      img.src="/brand/logo.png";
      img.alt="Fada";
      for (const node of [img.nextElementSibling,img.parentElement?.nextElementSibling]) {
        if (node?.textContent.trim()==="GoClaw") node.classList.add("fada-hidden-wordmark");
      }
    }
    const sidebar=document.querySelector("aside");
    if (!sidebar || sidebar.querySelector(".fada-native-nav")) return;
    const nav=document.createElement("nav");
    nav.className="fada-native-nav";
    nav.setAttribute("aria-label","Hệ thống nội bộ Fada");
    const title=document.createElement("strong");
    title.textContent="Hệ thống nội bộ Fada";
    nav.append(title);
    const destinations=[["Công việc","/jobs/board"],["Agent cá nhân","/ai/agents"],["Skill cá nhân","/ai/skills"]];
    if (!session.staff) destinations.push(["Báo cáo","/report"]);
    for (const [label,href] of destinations) {
      const link=document.createElement("a");
      link.href=href;
      link.textContent=label;
      nav.append(link);
    }
    if (sidebar.firstElementChild) sidebar.firstElementChild.after(nav);
    else sidebar.prepend(nav);
  }

  function schedule() {
    if (queued) return;
    queued=true;
    requestAnimationFrame(render);
  }
  new MutationObserver(schedule).observe(document.documentElement,{childList:true,subtree:true});
  schedule();
})();
