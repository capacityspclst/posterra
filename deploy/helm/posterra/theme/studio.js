/*
 * Posterra Studio brand layer. Runs after Langflow's app has loaded and keeps
 * re-applying as the single-page app re-renders:
 *  - the Posterra mark and wordmark in the header,
 *  - Posterra's voice for the words a builder sees most (theme README),
 *  - no links to Langflow's GitHub and Discord,
 *  - "Sign out" ends the Posterra session (oauth2-proxy), not only Langflow's,
 *  - a Publish button that publishes the open agent through the Posterra
 *    platform (its own gateway key, endpoint and embed code),
 *  - an "Admin console" link in the header for platform admins (and
 *    compliance officers), back to the Posterra console.
 * No colors here: styling lives in posterra-theme.css and studio.css.
 */
(function () {
  "use strict";

  var PRODUCT = "Posterra Studio";
  var COPY = [
    ["Welcome to Langflow", "Let's build your first agent"],
    ["Your new favorite way to ship Agents", "Pick what it should help with and we'll set up the pieces."],
    ["Create first flow", "Create your first agent"],
    ["New Flow", "New agent"],
    ["Let us set things up first", "Start with an approved template"],
    ["Add a model provider to describe your flow with AI, or pick a template below to get going right away.", "Choose a template to use the models your organization has already made available."],
    ["Browse more...", "Browse templates"],
    ["Already have a flow? Drag and drop to upload.", "Already have an agent file? Drag and drop it here."],
  ];
  var HIDE = [
    '[data-testid="empty_page_github_button"]',
    '[data-testid="empty_page_discord_button"]',
    '[data-testid="empty_page_logo_light"]',
    '[data-testid="empty_page_logo_dark"]',
    '[data-testid="menu_github_button"]',
    '[data-testid="menu_discord_button"]',
    '[data-testid="menu_twitter_button"]',
  ];
  // Clickable items hidden by their visible text (upstream community links).
  var HIDE_TEXT = ["Star repo for updates", "Join the community", "New Custom Component"];
  // Same-origin path to the Posterra Platform API (routed by the Studio proxy).
  var API = "/posterra-api";

  function markUrl() {
    return document.body.classList.contains("dark") ? "./posterra/posterra-mark-dark.svg" : "./posterra/posterra-mark.svg";
  }

  function brandHeader() {
    var home = document.querySelector('[data-testid="app-header"] button[aria-label="Go to home"]');
    if (!home) return;
    var img = home.querySelector("img.posterra-mark");
    if (!img) {
      home.innerHTML = "";
      home.classList.add("posterra-home");
      img = document.createElement("img");
      img.className = "posterra-mark";
      img.alt = "";
      var word = document.createElement("span");
      word.className = "posterra-wordmark";
      word.textContent = "posterra";
      home.appendChild(img);
      home.appendChild(word);
    }
    var want = markUrl();
    if (img.getAttribute("src") !== want) img.setAttribute("src", want);
  }

  function hideLinks() {
    HIDE.forEach(function (sel) {
      document.querySelectorAll(sel).forEach(function (el) {
        el.style.display = "none";
      });
    });
    document.querySelectorAll("button, a, [role=menuitem]").forEach(function (el) {
      if (HIDE_TEXT.indexOf(el.textContent.trim()) !== -1) el.style.display = "none";
    });
    document.querySelectorAll('[data-testid="header_right_section_wrapper"] button').forEach(function (b) {
      var label = b.querySelector(".sr-only");
      if (label && /GitHub|Discord/.test(label.textContent)) b.style.display = "none";
    });
  }

  function rewriteText(root) {
    var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
    var node;
    while ((node = walker.nextNode())) {
      var parent = node.parentElement;
      if (!parent || parent.closest("textarea, input, [contenteditable], .react-flow__node, pre, code, .posterra-dialog"))
        continue;
      var text = node.nodeValue;
      var next = text;
      for (var i = 0; i < COPY.length; i++) {
        if (next.trim() === COPY[i][0]) next = next.replace(COPY[i][0], COPY[i][1]);
      }
      if (next.indexOf("Langflow") !== -1 && !parent.closest("a[href*='langflow.org'], a[href*='docs']")) {
        next = next.replace(/Langflow/g, PRODUCT);
      }
      if (next !== text) node.nodeValue = next;
    }
  }

  function signOutThroughPosterra(event) {
    var item = event.target.closest("[role=menuitem], button");
    if (!item || item.textContent.trim() !== "Logout") return;
    event.preventDefault();
    event.stopPropagation();
    fetch("./api/v1/logout", { method: "POST", credentials: "include" }).finally(function () {
      window.location.href = "/oauth2/sign_out?rd=" + encodeURIComponent(window.location.origin + "/");
    });
  }

  // ------------------------------------------------------------ publish
  function flowId() {
    var m = window.location.pathname.match(/\/flow\/([0-9a-fA-F-]{36})/);
    return m ? m[1] : null;
  }

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function request(method, path, body) {
    return fetch(API + path, {
      method: method,
      credentials: "include",
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    }).then(function (r) {
      return r
        .json()
        .catch(function () {
          return {};
        })
        .then(function (data) {
          if (!r.ok) throw new Error(data.detail || "Something went wrong (" + r.status + ").");
          return data;
        });
    });
  }

  function closeDialog() {
    var current = document.querySelector("dialog.posterra-dialog[open]");
    if (current) current.close();
  }

  function copyRow(label, value) {
    var row = el("div", "posterra-field");
    row.appendChild(el("div", "posterra-field-label", label));
    var box = el("div", "posterra-copy");
    var pre = el("pre", "posterra-secret", value);
    var btn = el("button", "posterra-btn posterra-btn-ghost", "Copy");
    btn.type = "button";
    btn.onclick = function () {
      navigator.clipboard.writeText(value).then(function () {
        btn.textContent = "Copied";
        setTimeout(function () {
          btn.textContent = "Copy";
        }, 1500);
      });
    };
    box.appendChild(pre);
    box.appendChild(btn);
    row.appendChild(box);
    return row;
  }

  function dialog(title, build) {
    closeDialog();
    var box = el("dialog", "posterra-dialog");
    box.setAttribute("aria-label", title);
    box.appendChild(el("h2", "posterra-dialog-title", title));
    var body = el("div", "posterra-dialog-body");
    box.appendChild(body);
    var foot = el("div", "posterra-dialog-foot");
    box.appendChild(foot);
    box.addEventListener("click", function (event) {
      if (event.target !== box) return;
      var bounds = box.getBoundingClientRect();
      if (event.clientX < bounds.left || event.clientX > bounds.right ||
          event.clientY < bounds.top || event.clientY > bounds.bottom) closeDialog();
    });
    box.addEventListener("close", function () { box.remove(); }, { once: true });
    build(body, foot);
    document.body.appendChild(box);
    box.showModal();

  }

  function showPublished(data) {
    dialog(data.name + " is live", function (body, foot) {
      body.appendChild(
        el(
          "p",
          null,
          "It has its own gateway key, so its usage and budget are tracked on their own. " +
            "Anyone with the API key below can call it. Keep the key private: it is shown only once."
        )
      );
      body.appendChild(copyRow("Endpoint", data.endpoint));
      if (data.api_key) body.appendChild(copyRow("API key", data.api_key));
      body.appendChild(copyRow("Try it from a terminal", data.curl));
      body.appendChild(copyRow("Add it to a web page", data.embed));
      var models = (data.models || []).join(", ");
      if (models) body.appendChild(el("p", "posterra-muted", "Models it may use: " + models + "."));
      var done = el("button", "posterra-btn posterra-btn-primary", "Done");
      done.type = "button";
      done.onclick = closeDialog;
      foot.appendChild(done);
    });
  }

  function showSentForReview(data) {
    dialog("Sent for review", function (body, foot) {
      body.appendChild(el("p", null, data.message));
      body.appendChild(
        el(
          "p",
          "posterra-muted",
          "A reviewer sees its description and components, and the models and budget it would get. " +
            "You can keep testing it in the Playground meanwhile."
        )
      );
      var done = el("button", "posterra-btn posterra-btn-primary", "Done");
      done.type = "button";
      done.onclick = closeDialog;
      foot.appendChild(done);
    });
  }

  // The Publish button's label for where the agent is in its review.
  function markButton(btn, a) {
    btn.dataset.state = a.status || "draft";
    if (typeof a.review_required === "boolean") btn.dataset.reviewRequired = String(a.review_required);
    btn.dataset.note = a.review_note || "";
    btn.dataset.reviewer = a.reviewed_by || "";
    if (a.status === "published") {
      btn.textContent = "Republish";
      btn.title = "Published. Republish to show the endpoint and a new API key.";
    } else if (a.status === "pending" && btn.dataset.reviewRequired !== "false") {
      btn.textContent = "Waiting for review";
      btn.title = "A reviewer has to approve this agent before it is published.";
    } else if (a.status === "approved" && btn.dataset.reviewRequired !== "true") {
      btn.textContent = "Publish agent";
      btn.title = "Approved" + (a.reviewed_by ? " by " + a.reviewed_by : "") + ". Publish to get its endpoint and key.";
    } else if (a.status === "rejected") {
      btn.textContent = btn.dataset.reviewRequired === "false" ? "Publish agent" : "Resubmit for review";
      btn.title = "Not approved" + (a.review_note ? ": " + a.review_note : "") + ". Change it and send it again.";
    } else {
      btn.textContent = btn.dataset.reviewRequired === "true" ? "Submit for review" : "Publish agent";
      btn.title = "";
    }
  }

  function publish(button) {
    var id = flowId();
    if (!id) return;
    var statusKnown = typeof button.dataset.reviewRequired === "string";
    var state = button.dataset.state || "draft";
    var reviewRequired = statusKnown
      ? button.dataset.reviewRequired === "true"
      : state === "pending" || state === "rejected";
    var resubmitting = reviewRequired && (state === "pending" || state === "rejected");
    var label = reviewRequired ? (resubmitting ? "Resubmit for review" : "Submit for review") : "Publish agent";
    if (state === "published") label = "Republish";
    if (!statusKnown && !button.dataset.state) label = "Continue";
    var title = state === "pending" && reviewRequired ? "Waiting for a reviewer" : label === "Continue" ? "Publish options" : label + "?";
    dialog(title, function (body, foot) {
      if (state === "pending" && reviewRequired) {
        body.appendChild(
          el(
            "p",
            null,
            "A reviewer has to approve this agent before it is published. " +
              "If you've changed it since you asked, send it again so they see the latest version."
          )
        );
      } else if (state === "rejected") {
        body.appendChild(
          el("p", null, (button.dataset.reviewer || "The reviewer") + " didn't approve it" + (button.dataset.note ? ":" : "."))
        );
        if (button.dataset.note) body.appendChild(el("blockquote", "posterra-note", button.dataset.note));
        if (reviewRequired) body.appendChild(el("p", "posterra-muted", "Make the changes, then send it again."));
      }
      if (reviewRequired && state !== "pending" && state !== "rejected") {
        var detail = state === "approved" ? "This draft needs a current approval. " : "";
        body.appendChild(el("p", null, detail + "A reviewer must approve this draft before you can publish it. You can keep testing in the Playground."));
      } else if (label === "Continue") {
        body.appendChild(el("p", null, "Posterra will check whether this draft needs review and show the result here."));
      } else if (!reviewRequired) {
        body.appendChild(
          el(
            "p",
            null,
            "Publishing gives the agent its own gateway key and an endpoint your team can call. " +
              "Its model usage then counts against its own budget. Changes you make later go live when you save."
          )
        );
        if (state === "approved")
          body.appendChild(el("p", "posterra-muted", "Approved" + (button.dataset.reviewer ? " by " + button.dataset.reviewer : "") + "."));
      }
      var error = el("p", "posterra-error");
      body.appendChild(error);
      var cancel = el("button", "posterra-btn posterra-btn-ghost", "Cancel");
      cancel.type = "button";
      cancel.onclick = closeDialog;
      var go = el("button", "posterra-btn posterra-btn-primary", label);
      go.type = "button";
      go.onclick = function () {
        go.disabled = true;
        go.textContent = "Working…";
        error.textContent = "";
        request("POST", "/agents/" + id + "/publish", { create_api_key: true })
          .then(function (data) {
            data.review_required = data.status === "pending";
            markButton(button, data);
            if (data.status === "pending") showSentForReview(data);
            else showPublished(data);
          })
          .catch(function (e) {
            go.disabled = false;
            go.textContent = label;
            error.textContent = e.message;
          });
      };
      foot.appendChild(cancel);
      foot.appendChild(go);
    });
  }

  function publishButton() {
    var share = document.querySelector('[data-testid="publish-button"]');
    var existing = document.querySelector(".posterra-publish");
    var id = flowId();
    if (!share || !id) {
      if (existing) existing.remove();
      return;
    }
    if (existing && existing.dataset.flow === id) return;
    if (existing) existing.remove();
    var btn = el("button", "posterra-btn posterra-btn-primary posterra-publish", "Checking status…");
    btn.disabled = true;
    btn.type = "button";
    btn.dataset.flow = id;
    function refreshStatus() {
      return request("GET", "/agents/" + id)
        .then(function (agent) { markButton(btn, agent); })
        .catch(function () {
          delete btn.dataset.reviewRequired;
          delete btn.dataset.state;
          btn.textContent = "Publish options";
          btn.title = "Posterra couldn’t check the current publishing status.";
        });
    }
    btn.onclick = function () {
      if (btn.getAttribute("aria-busy") === "true") return;
      btn.setAttribute("aria-busy", "true");
      refreshStatus().then(function () {
        btn.removeAttribute("aria-busy");
        if (btn.isConnected && flowId() === id) publish(btn);
      });
    };
    share.parentElement.insertBefore(btn, share);
    refreshStatus().then(function () { btn.disabled = false; });
  }

  var guideRequested = new URLSearchParams(window.location.search).get("guide") === "first-agent";

  function openFirstAgentGuide() {
    dialog("Create and test your first agent", function (body, foot) {
      var list = el("ol", "posterra-guide-steps");
      [
        ["Choose a template", "Select Create your first agent or New agent, then Browse templates. Pick a template for your task. If templates are missing, ask your admin to check the Studio catalog."],
        ["Test in the Playground", "Open the agent and select Playground. Ask a question you know the answer to. For a document agent, upload a sample document first and ask about a specific detail in it."],
        ["Check access and publish", "Check which model, documents and connections the agent uses. Choose Submit for review when required or Publish agent when available. My agents in the console shows any pending request or reviewer feedback."],
      ].forEach(function (step) {
        var item = el("li");
        item.appendChild(el("strong", null, step[0]));
        item.appendChild(el("p", null, step[1]));
        list.appendChild(item);
      });
      body.appendChild(list);
      var done = el("button", "posterra-btn posterra-btn-primary", "Continue in Studio");
      done.type = "button";
      done.onclick = closeDialog;
      foot.appendChild(done);
    });
  }

  function firstAgentGuide() {
    var header = document.querySelector('[data-testid="header_right_section_wrapper"]');
    if (!header || !me || !(me.is_builder || me.is_admin)) return;
    var guide = header.querySelector(".posterra-guide");
    if (!guide) {
      guide = el("button", "posterra-btn posterra-btn-ghost posterra-guide", "First agent guide");
      guide.type = "button";
      guide.onclick = openFirstAgentGuide;
      header.insertBefore(guide, header.firstChild);
    }
    if (guideRequested) {
      guideRequested = false;
      var url = new URL(window.location.href);
      url.searchParams.delete("guide");
      window.history.replaceState(window.history.state, "", url.href);
      openFirstAgentGuide();
    }
  }

  // Who is signed in, asked once: admins get a link back to the console.
  var me = null;
  request("GET", "/me")
    .then(function (data) {
      me = data;
      schedule();
    })
    .catch(function () {
      /* Posterra platform not reachable: no console link */
    });

  function consoleLink() {
    if (!me || !me.console_url || !(me.is_admin || me.is_compliance || me.is_builder)) return;
    var right = document.querySelector('[data-testid="header_right_section_wrapper"]');
    if (!right || right.querySelector(".posterra-console-link")) return;
    var admin = me.is_admin || me.is_compliance;
    var a = el("a", "posterra-btn posterra-btn-ghost posterra-console-link", admin ? "Admin console" : "My agents");
    a.href = admin ? me.console_url : me.console_url.replace(/\/$/, "") + "/my-ai";
    a.title = admin
      ? "Back to the Posterra admin console"
      : "See your agents and publishing requests in My workspace";
    right.insertBefore(a, right.firstChild);
  }

  var queued = false;
  function apply() {
    queued = false;
    if (document.title !== PRODUCT) document.title = PRODUCT;
    brandHeader();
    hideLinks();
    publishButton();
    consoleLink();
    firstAgentGuide();
    if (document.body) rewriteText(document.body);
  }
  function schedule() {
    if (!queued) {
      queued = true;
      window.requestAnimationFrame(apply);
    }
  }

  document.addEventListener("click", signOutThroughPosterra, true);
  new MutationObserver(schedule).observe(document.documentElement, {
    childList: true,
    subtree: true,
    characterData: true,
    attributes: true,
    attributeFilter: ["class"],
  });
  schedule();
})();
