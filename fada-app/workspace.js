for (const form of document.querySelectorAll("form[data-upload]")) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const file=form.querySelector("input[type=file]").files[0];
    const button=form.querySelector("button");
    const status=form.querySelector('[role="status"]');
    button.disabled=true;
    try {
      if (!file || file.size>4194304) throw new Error("Chọn tệp tối đa 4 MB.");
      const response=await fetch(form.dataset.upload,{
        method:"POST",headers:{"X-Fada-Filename":encodeURIComponent(file.name)},body:file,
      });
      if (!response.ok) throw new Error("Chưa lưu được tệp. Mỗi công việc nhận tối đa 10 tệp.");
      window.location.reload();
    } catch (error) {
      status.textContent=error.message;
      button.disabled=false;
    }
  });
}
for (const button of document.querySelectorAll("[data-insert-brief]")) {
  button.addEventListener("click", () => {
    const input=button.form.querySelector("textarea[name=request]");
    if (!input.value.trim()) input.value=button.dataset.insertBrief;
    else input.value=(input.value+"\n\n"+button.dataset.insertBrief).slice(0,24000);
    input.focus();
  });
}
for (const button of document.querySelectorAll("[data-copy-output]")) {
  button.addEventListener("click", async () => {
    const output=document.querySelector("#agent-output");
    try {
      await navigator.clipboard.writeText(output.textContent);
      button.textContent="Đã sao chép";
    } catch {
      const selection=window.getSelection();
      const range=document.createRange();
      range.selectNodeContents(output);
      selection.removeAllRanges();
      selection.addRange(range);
      button.textContent="Nhấn Ctrl+C để sao chép";
    }
  });
}
