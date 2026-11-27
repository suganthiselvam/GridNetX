/**
 * GridNetX AI Assistant Client Script
 * -----------------------------------
 * Manages UI interactions, quick topic prompts, CSRF transmission,
 * message formatting, and safe read-only communication with /api/chat.
 */
(function() {
  'use strict';

  function escapeHtml(str) {
    if (!str) return '';
    return str
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#039;');
  }

  function formatMarkdown(text) {
    if (!text) return '';
    var escaped = escapeHtml(text);

    // Headers
    escaped = escaped.replace(/^### (.*$)/gim, '<h4 class="chat-h4">$1</h4>');
    escaped = escaped.replace(/^## (.*$)/gim, '<h3 class="chat-h3">$1</h3>');

    // Bold & Italics
    escaped = escaped.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
    escaped = escaped.replace(/\*(.*?)\*/g, '<em>$1</em>');

    // Code blocks / inline code
    escaped = escaped.replace(/`([^`]+)`/g, '<code class="chat-code">$1</code>');

    // Bullet points
    escaped = escaped.replace(/^\s*-\s+(.*$)/gim, '<li class="chat-li">$1</li>');
    escaped = escaped.replace(/(<li class="chat-li">.*<\/li>)/gms, '<ul class="chat-ul">$1</ul>');

    // Numbered points
    escaped = escaped.replace(/^\s*\d+\.\s+(.*$)/gim, '<li class="chat-oli">$1</li>');

    // Paragraph line breaks
    escaped = escaped.replace(/\n\n+/g, '</p><p>');
    escaped = '<p>' + escaped + '</p>';
    escaped = escaped.replace(/<p><\/p>/g, '');
    return escaped;
  }

  function initChatbot() {
    var toggleBtn = document.getElementById('aiChatToggleBtn');
    var closeBtn = document.getElementById('aiChatCloseBtn');
    var panel = document.getElementById('aiChatPanel');
    var form = document.getElementById('aiChatForm');
    var input = document.getElementById('aiChatInput');
    var messagesContainer = document.getElementById('aiChatMessages');
    var sendBtn = document.getElementById('aiChatSendBtn');

    if (!panel) return;

    function openChat() {
      panel.style.display = 'flex';
      panel.setAttribute('aria-hidden', 'false');
      if (toggleBtn) toggleBtn.setAttribute('aria-expanded', 'true');
      if (input) input.focus();
      scrollToBottom();
    }

    function closeChat() {
      panel.style.display = 'none';
      panel.setAttribute('aria-hidden', 'true');
      if (toggleBtn) toggleBtn.setAttribute('aria-expanded', 'false');
    }

    function toggleChat() {
      if (panel.style.display === 'none' || !panel.style.display) {
        openChat();
      } else {
        closeChat();
      }
    }

    window.toggleAIChat = toggleChat;

    if (toggleBtn) toggleBtn.addEventListener('click', toggleChat);
    if (closeBtn) closeBtn.addEventListener('click', closeChat);

    document.addEventListener('keydown', function(e) {
      if (e.key === 'Escape' && panel.style.display === 'flex') {
        closeChat();
      }
    });

    function scrollToBottom() {
      if (messagesContainer) {
        messagesContainer.scrollTop = messagesContainer.scrollHeight;
      }
    }

    function appendMessage(sender, htmlContent) {
      if (!messagesContainer) return;
      var msgDiv = document.createElement('div');
      msgDiv.className = 'ai-msg ai-msg-' + sender;

      var avatar = document.createElement('div');
      avatar.className = 'ai-msg-avatar';
      avatar.textContent = sender === 'bot' ? 'GNX' : 'User';

      var bubble = document.createElement('div');
      bubble.className = 'ai-msg-bubble';
      bubble.innerHTML = htmlContent;

      msgDiv.appendChild(avatar);
      msgDiv.appendChild(bubble);
      messagesContainer.appendChild(msgDiv);
      scrollToBottom();
    }

    function getCsrfToken() {
      var meta = document.querySelector('meta[name="csrf-token"]');
      return meta ? meta.getAttribute('content') : '';
    }

    function sendMessage(msgText) {
      var text = (msgText || '').trim();
      if (!text) return;

      appendMessage('user', '<p>' + escapeHtml(text) + '</p>');
      if (input) input.value = '';

      // Typing indicator
      var typingId = 'typing-' + Date.now();
      var typingHtml = '<p class="ai-typing"><span class="dot"></span> Analyzing grid data...</p>';
      appendMessage('bot', '<div id="' + typingId + '">' + typingHtml + '</div>');

      if (sendBtn) sendBtn.disabled = true;

      fetch('/api/chat', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': getCsrfToken()
        },
        body: JSON.stringify({ message: text })
      })
      .then(function(res) {
        if (res.status === 401) {
          throw new Error('Authentication required. Please sign in to consult the assistant.');
        }
        if (res.status === 400) {
          throw new Error('Security token validation failed. Please refresh the page.');
        }
        if (!res.ok) {
          throw new Error('Assistant communication error (HTTP ' + res.status + ').');
        }
        return res.json();
      })
      .then(function(data) {
        var typingEl = document.getElementById(typingId);
        if (typingEl && typingEl.parentElement) {
          typingEl.parentElement.innerHTML = formatMarkdown(data.reply || 'No response generated.');
        }
        scrollToBottom();
      })
      .catch(function(err) {
        var typingEl = document.getElementById(typingId);
        if (typingEl && typingEl.parentElement) {
          typingEl.parentElement.innerHTML = '<p class="ai-error">Error: ' + escapeHtml(err.message) + '</p>';
        }
        scrollToBottom();
      })
      .finally(function() {
        if (sendBtn) sendBtn.disabled = false;
        if (input) input.focus();
      });
    }

    window.handleAIChatSubmit = function(e) {
      e.preventDefault();
      if (input) sendMessage(input.value);
    };

    // Quick chips
    document.querySelectorAll('.ai-chip').forEach(function(chip) {
      chip.addEventListener('click', function() {
        var q = this.getAttribute('data-query');
        if (q) sendMessage(q);
      });
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initChatbot);
  } else {
    initChatbot();
  }
})();
