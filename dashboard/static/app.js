/* ================================================================
   WeChat AI Reply Agent — Dashboard Vue3 App
   ================================================================ */

const { createApp, ref, computed, onMounted, onUnmounted, nextTick } = Vue;

createApp({
  setup() {
    // ---- 状态 ----
    const pendingMessages = ref([]);
    const selectedContact = ref(null);
    const filterText = ref("");
    const wsConnected = ref(false);
    const toasts = ref([]);
    let ws = null;
    let toastId = 0;

    // ---- 计算属性 ----

    const pendingCount = computed(() => pendingMessages.value.length);

    const contactsCount = computed(() => {
      const contacts = new Set(
        pendingMessages.value.map(m => m.contact_name)
      );
      return contacts.size;
    });

    const groupedMessages = computed(() => {
      const groups = {};
      const filter = filterText.value.toLowerCase();

      for (const msg of pendingMessages.value) {
        if (filter && !msg.contact_name.toLowerCase().includes(filter)) {
          continue;
        }
        if (!groups[msg.contact_name]) {
          groups[msg.contact_name] = {
            contact_name: msg.contact_name,
            count: 0,
            last_message: msg.message_content.slice(0, 30),
          };
        }
        groups[msg.contact_name].count++;
        groups[msg.contact_name].last_message = msg.message_content.slice(0, 30);
      }

      return Object.values(groups).sort(
        (a, b) => b.count - a.count
      );
    });

    const selectedMessages = computed(() => {
      if (!selectedContact.value) return [];
      return pendingMessages.value
        .filter(m => m.contact_name === selectedContact.value)
        .sort((a, b) => b.created_at - a.created_at);
    });

    const policyModeText = ref("selective");

    // ---- 方法 ----

    function addToast(message, type = "info") {
      const id = ++toastId;
      toasts.value.push({ id, message, type });
      setTimeout(() => {
        toasts.value = toasts.value.filter(t => t.id !== id);
      }, 3000);
    }

    function selectContact(contactName) {
      selectedContact.value = contactName;
    }

    function filterMessages() {
      // groupedMessages 自动响应
    }

    async function refreshMessages() {
      await fetchPendingMessages();
      addToast("已刷新", "info");
    }

    async function fetchPendingMessages() {
      try {
        const res = await fetch("/api/pending?limit=100");
        if (res.ok) {
          const data = await res.json();
          // 附加编辑状态
          pendingMessages.value = data.map(m => ({
            ...m,
            editing: false,
            editText: m.reply_content,
          }));
        }
      } catch (e) {
        console.error("获取待确认消息失败:", e);
      }
    }

    async function fetchPolicy() {
      try {
        const res = await fetch("/api/policy");
        if (res.ok) {
          const data = await res.json();
          const modeMap = {
            all_confirm: "全部确认",
            all_auto: "全自动",
            selective: "选择性",
          };
          policyModeText.value = modeMap[data.mode] || data.mode;
        }
      } catch (e) {
        // 忽略
      }
    }

    function startEdit(msg) {
      msg.editing = true;
      msg.editText = msg.reply_content;
    }

    function cancelEdit(msg) {
      msg.editing = false;
      msg.editText = msg.reply_content;
    }

    async function approve(msg) {
      await doAction(msg.id, "approve");
    }

    async function confirmEdit(msg) {
      await doAction(msg.id, "edit", msg.editText);
      msg.editing = false;
    }

    async function reject(msg) {
      await doAction(msg.id, "reject");
    }

    async function regenerate(msg) {
      await doAction(msg.id, "regenerate");
      addToast("已标记重新生成", "info");
    }

    async function doAction(msgId, action, editedText = null) {
      try {
        const res = await fetch("/api/action", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            msg_id: msgId,
            action: action,
            edited_text: editedText,
          }),
        });
        const result = await res.json();

        if (res.ok) {
          // 更新本地状态
          const msg = pendingMessages.value.find(m => m.id === msgId);
          if (msg) {
            if (action === "approve" || action === "edit") {
              msg.status = result.status;
            } else if (action === "reject") {
              msg.status = "rejected";
            }
          }
          addToast(result.message || "操作成功", "success");
        } else {
          addToast(result.detail || "操作失败", "error");
        }

        // 刷新列表
        await fetchPendingMessages();
      } catch (e) {
        console.error("doAction error:", e);
        addToast("错误: " + (e.message || String(e)), "error");
      }
    }

    async function batchApproveAll() {
      if (!selectedContact.value) return;
      const msgs = selectedMessages.value.filter(m => m.status === "pending");
      for (const msg of msgs) {
        await doAction(msg.id, "approve");
      }
      addToast("批量发送完成", "success");
    }

    async function batchRejectAll() {
      if (!selectedContact.value) return;
      const msgs = selectedMessages.value.filter(m => m.status === "pending");
      for (const msg of msgs) {
        await doAction(msg.id, "reject");
      }
      addToast("批量拒绝完成", "success");
    }

    function statusText(status) {
      const map = {
        pending: "待确认",
        approved: "已批准",
        edited: "已编辑",
        sent: "已发送",
        failed: "发送失败",
        rejected: "已拒绝",
        sending: "发送中",
      };
      return map[status] || status;
    }

    // ---- WebSocket ----

    function connectWebSocket() {
      const protocol = location.protocol === "https:" ? "wss:" : "ws:";
      const url = `${protocol}//${location.host}/ws`;

      ws = new WebSocket(url);

      ws.onopen = () => {
        wsConnected.value = true;
        console.log("WebSocket 已连接");
      };

      ws.onclose = () => {
        wsConnected.value = false;
        // 5 秒后重连
        setTimeout(connectWebSocket, 5000);
      };

      ws.onerror = () => {
        wsConnected.value = false;
      };

      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data);
          if (msg.type === "pending") {
            // 新待确认消息 → 刷新列表
            fetchPendingMessages();
            // 震动通知 (如果浏览器支持)
            if ("vibrate" in navigator && document.hidden) {
              navigator.vibrate(200);
            }
          } else if (msg.type === "pong") {
            // 心跳响应
          }
        } catch (e) {
          console.error("WebSocket 消息解析失败:", e);
        }
      };

      // 心跳
      setInterval(() => {
        if (ws && ws.readyState === WebSocket.OPEN) {
          ws.send("ping");
        }
      }, 30000);
    }

    // ---- 生命周期 ----

    onMounted(() => {
      fetchPendingMessages();
      fetchPolicy();
      connectWebSocket();

      // 定时刷新 (30 秒)
      const timer = setInterval(fetchPendingMessages, 30000);
      onUnmounted(() => clearInterval(timer));
    });

    onUnmounted(() => {
      if (ws) {
        ws.close();
      }
    });

    return {
      pendingMessages,
      selectedContact,
      filterText,
      wsConnected,
      toasts,
      pendingCount,
      contactsCount,
      groupedMessages,
      selectedMessages,
      policyModeText,
      selectContact,
      filterMessages,
      refreshMessages,
      approve,
      confirmEdit,
      reject,
      regenerate,
      startEdit,
      cancelEdit,
      batchApproveAll,
      batchRejectAll,
      statusText,
    };
  },
}).mount("#app");
