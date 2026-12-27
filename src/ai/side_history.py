"""Bounded replay when a live reader conversation isn't available."""


def compact_history(history, budget):
    """Keep full recent turns, then extract earlier questions and answer excerpts."""
    pairs = []
    for turn in history:
        if turn.get('error'):
            continue
        # Preserve what “this paragraph” referred to after a cold start.
        # Never reattach old note selections under a potentially narrower scope.
        quotes = [s['quote'] for s in turn.get('sources', []) if s.get('replyID')]
        question = turn['question']
        if quotes:
            question += '\n[AI 回答节选] ' + '\n'.join(quotes)[:1200]
        pairs.append((question, turn['answer']))
    if not pairs or budget < 20:
        return ''

    def excerpt(text, limit):
        if len(text) <= limit:
            return text
        cut = limit // 2
        return text[:cut] + '…' + text[-(limit - cut - 1):]

    def render(q, a):
        return f'问 {q}\n答 {a}\n'

    if sum(len(q) + len(a) + 6 for q, a in pairs) <= budget:
        return ''.join(render(q, a) for q, a in pairs)

    recent = []
    left = budget
    for q, a in reversed(pairs):
        cost = len(q) + len(a) + 6
        if cost > left - (budget // 5 if len(pairs) > 1 else 0):
            break
        recent.append(render(q, a))
        left -= cost
    if not recent:
        q, a = pairs[-1]
        room = left - (left // 5 if len(pairs) > 1 else 0) - 6
        q = excerpt(q, max(3, room // 3))
        recent.append(render(q, excerpt(a, room - len(q))))
        left -= len(recent[-1])
    earlier = pairs[:-len(recent)]
    label = '较早问答节选\n'
    left -= len(label)
    snippets = []
    for index, (q, a) in enumerate(earlier):
        if left < 16:
            break
        room = min(512, left // (len(earlier) - index))
        if room < 16:
            continue
        q = excerpt(q, room // 3)
        snippets.append(render(q, excerpt(a, room - len(q) - 6)))
        left -= len(snippets[-1])
    return (label if snippets else '') + ''.join(snippets + recent[::-1])
