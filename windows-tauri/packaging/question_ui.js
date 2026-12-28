// Fixed WebView2 probe for the synthetic installer workspace. Return only a
// stage number to the host. The next tick observes React's committed state.
(() => {
  const find = selector => document.querySelector(selector);
  const panel = find('.sq-panel');
  if (!panel) {
    find('button[aria-label="随读提问"]:enabled')?.click();
    return 11;
  }
  if (!find('.sq-model-btn')?.textContent.includes('LocalSmoke')) return 12;
  if (!window.__sqProbeSent) {
    const field = find('textarea.sq-input:enabled');
    if (!field) return 13;
    if (!field.value) {
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
      setter.call(field, '验证随读提问流程');
      field.dispatchEvent(new Event('input', { bubbles: true }));
      return 13;
    }
    const send = find('button[aria-label="发送"]:enabled');
    if (!send) return 14;
    window.__sqProbeSent = true;
    send.click();
    return 15;
  }
  const doc = find('iframe.question-transcript')?.contentDocument;
  const answer = doc?.querySelector('.answer');
  if (!answer?.innerText.includes('SMOKE-ANSWER-OK')) return 15;
  const details = doc.querySelector('details.tools');
  if (!details?.open) {
    details?.querySelector('summary')?.click();
    return 16;
  }
  const reason = doc.querySelector('.reasoning');
  if (doc.querySelector('.error')?.textContent.trim() ||
      !doc.querySelector('.tool-list')?.innerText.includes('查阅笔记') ||
      !reason?.getClientRects().length || !reason.innerText.includes('SMOKE-REASON-1') ||
      !reason.innerText.includes('SMOKE-REASON-2')) return 17;
  if (find('.sq-source-jump')?.innerText.includes('SMOKE-ANSWER-OK') &&
      document.activeElement === find('textarea.sq-input')) return 0;
  const follow = doc.querySelector('#followup');
  if (follow && !follow.hidden) {
    follow.click();
    return 19;
  }
  answer.scrollIntoView({ block: 'center' });
  doc.getSelection().selectAllChildren(answer.querySelector('p') ?? answer);
  return 18;
})()
