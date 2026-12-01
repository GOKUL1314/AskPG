(() => {
  const chatFeed = document.getElementById("chat-feed");
  const chatForm = document.getElementById("chat-form");
  const chatInput = document.getElementById("chat-input");
  const sendButton = document.getElementById("send-button");

  const sessionId =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `session-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;

  let isWaiting = false;

  if (typeof marked !== "undefined" && typeof marked.setOptions === "function") {
    marked.setOptions({
      gfm: true,
      breaks: true,
    });
  }

  function scrollToBottom() {
    chatFeed.scrollTop = chatFeed.scrollHeight;
  }

  function resizeInput() {
    chatInput.style.height = "auto";
    chatInput.style.height = `${Math.min(chatInput.scrollHeight, 160)}px`;
  }

  function updateSendState() {
    sendButton.disabled = isWaiting || chatInput.value.trim().length === 0;
  }

  function renderBotMarkdown(container, text) {
    if (typeof marked === "undefined" || typeof DOMPurify === "undefined") {
      container.textContent = text;
      return;
    }

    const rawHtml = marked.parse(text);
    container.innerHTML = DOMPurify.sanitize(rawHtml);

    container.querySelectorAll("a").forEach((anchor) => {
      if (anchor.hasAttribute("href")) {
        anchor.setAttribute("target", "_blank");
        anchor.setAttribute("rel", "noopener noreferrer");
      }
    });

    container.querySelectorAll("table").forEach((table) => {
      const wrapper = document.createElement("div");
      wrapper.className = "table-wrap";
      table.parentNode.insertBefore(wrapper, table);
      wrapper.appendChild(table);
    });
  }

  function appendMessage(role, text, isError = false) {
    const row = document.createElement("div");
    row.className = `message-row ${role}${isError ? " error" : ""}`;

    const content = document.createElement("div");
    if (role === "user") {
      content.className = "user-message";
      content.textContent = text;
    } else {
      content.className = "bot-message";
      if (isError) {
        content.textContent = text;
      } else {
        renderBotMarkdown(content, text);
      }
    }

    row.appendChild(content);
    chatFeed.appendChild(row);
    scrollToBottom();
    return row;
  }

  function showTypingIndicator() {
    const row = document.createElement("div");
    row.className = "message-row bot";

    const content = document.createElement("div");
    content.className = "bot-message";

    const indicator = document.createElement("div");
    indicator.className = "typing-indicator";
    indicator.setAttribute("aria-label", "Assistant is typing");

    for (let i = 0; i < 3; i += 1) {
      const dot = document.createElement("span");
      dot.className = "typing-dot";
      indicator.appendChild(dot);
    }

    content.appendChild(indicator);
    row.appendChild(content);
    chatFeed.appendChild(row);
    scrollToBottom();
    return row;
  }

  async function sendMessage() {
    const message = chatInput.value.trim();
    if (!message || isWaiting) {
      return;
    }

    isWaiting = true;
    chatInput.value = "";
    resizeInput();
    updateSendState();

    appendMessage("user", message);
    const typingRow = showTypingIndicator();

    try {
      const response = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: sessionId,
          message,
        }),
      });

      const data = await response.json().catch(() => ({}));
      typingRow.remove();

      if (!response.ok) {
        const errorText = data.detail || `Request failed (${response.status}).`;
        appendMessage("bot", errorText, true);
        return;
      }

      appendMessage("bot", data.reply || "No response received.");
    } catch {
      typingRow.remove();
      appendMessage("bot", "Unable to reach the local server. Please check if it is running.", true);
    } finally {
      isWaiting = false;
      updateSendState();
      chatInput.focus();
    }
  }

  chatInput.addEventListener("input", () => {
    resizeInput();
    updateSendState();
  });

  chatInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      sendMessage();
    }
  });

  chatForm.addEventListener("submit", (event) => {
    event.preventDefault();
    sendMessage();
  });

  updateSendState();
})();
