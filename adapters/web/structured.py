"""Generic repeated-list and pagination extraction from already fetched HTML."""
from __future__ import annotations

from html.parser import HTMLParser
import re
from urllib.parse import urldefrag, urljoin, urlsplit


class Node:
    def __init__(self, tag='', attrs=()):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children = []
        self.parts = []
        self.parent = None

    def text(self):
        return ' '.join(' '.join(self.parts).split())

    def walk(self):
        pending = [self]
        while pending:
            node = pending.pop()
            yield node
            pending.extend(reversed(node.children))


class Tree(HTMLParser):
    VOID = {'area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node()
        self.stack = [self.root]
        self.text_events = []
        self.skip = 0
    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs)
        node.parent = self.stack[-1]
        self.stack[-1].children.append(node)
        if tag not in self.VOID:
            self.stack.append(node)
    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)
    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1,0,-1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return
    def handle_data(self, data):
        if not any(n.tag in {'script','style','template','noscript'} for n in self.stack):
            self.text_events.append((self.stack[-1], data))
            for node in self.stack:
                node.parts.append(data)


def _url(base, href):
    if not href:
        return None
    try:
        value = urldefrag(urljoin(base, href))[0]
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError:
        return None
    return value if parsed.scheme in ('http','https') and parsed.hostname else None


def extract(html, base):
    tree = Tree()
    tree.feed(html or '')
    root = tree.root
    groups = []
    for parent in root.walk():
        groups_by_key = {}
        for child in parent.children:
            key = (child.tag, tuple(sorted((child.attrs.get('class') or '').split())))
            if child.tag in {'li','article','tr','div','section'}:
                groups_by_key.setdefault(key, []).append(child)
        candidate_groups = list(groups_by_key.values())
        if len(candidate_groups) > 1 and any(len(group) >= 2 for group in candidate_groups):
            eligible = {id(child) for group in candidate_groups for child in group}
            candidate_groups.append([child for child in parent.children if id(child) in eligible])
        for children in candidate_groups:
            if len(children) < 2:
                continue
            found=[]
            for child in children:
                links = [n for n in child.walk() if n.tag == 'a' and n.text() and _url(base,n.attrs.get('href'))]
                if not links:
                    continue
                def link_score(link):
                    ancestors = []
                    node = link.parent
                    while node is not None and node is not child.parent:
                        ancestors.append(node.tag)
                        node = node.parent
                    return (any(tag in {'h1','h2','h3','h4','h5','h6'} for tag in ancestors), len(link.text()))
                # Repeated links within one card may contain a longer call to action.
                # Keep the first link to each destination unless a heading link is better.
                by_url = {}
                for candidate in links:
                    destination = _url(base, candidate.attrs.get('href'))
                    existing = by_url.get(destination)
                    if existing is None or (link_score(candidate)[0] and not link_score(existing)[0]):
                        by_url[destination] = candidate
                link=max(by_url.values(), key=link_score)
                numbers=[]
                # Each text event has one direct owner; exclude only the selected title subtree.
                numeric_parts = []
                for owner, data in tree.text_events:
                    node = owner
                    title_text = False
                    while node is not None and node is not child:
                        if node is link:
                            title_text = True
                        node = node.parent
                    if node is child and not title_text:
                        numeric_parts.append(data)
                numeric_text = ' '.join(' '.join(numeric_parts).split())
                for text in re.findall(r'(?<![\w.])-?\d+(?:[,.]\d+)*(?![\w.])',numeric_text):
                    try:
                        numbers.append(float(text.replace(',','')) if '.' in text else int(text.replace(',','')))
                    except ValueError:
                        pass
                found.append({'title':link.text(), 'url':_url(base,link.attrs.get('href')), 'numbers':numbers})
            if len(found)>=2:
                ancestry=[]
                node=parent
                while node is not None:
                    ancestry.append(node.tag)
                    node=node.parent
                rank=(not any(t in {'nav','header','footer','aside'} for t in ancestry),
                      any(t in {'main','article'} for t in ancestry) or all(c.tag=='article' for c in children),
                      len(found))
                groups.append((rank,found))
    items=max(groups,key=lambda group:group[0],default=(None,[]))[1]
    links=[n for n in root.walk() if n.tag=='a' and _url(base,n.attrs.get('href'))]
    next_url=None
    for node in links:
        rel=(node.attrs.get('rel') or '').lower().split()
        labels=[s.strip().lower() for s in (node.text(),node.attrs.get('aria-label') or '',node.attrs.get('title') or '')]
        if 'next' in rel or any(label in {'next','next page','다음','다음 페이지','다음쪽','다음 쪽','›','»','→'} for label in labels):
            next_url=_url(base,node.attrs.get('href'))
            break
    if next_url is None:
        for parent in root.walk():
            if parent.tag not in {'nav','div','ul','ol'}:
                continue
            current = [n for n in parent.walk()
                       if n.text().isdigit() and (
                           n.attrs.get('aria-current') in {'page', 'true'}
                           or {'active', 'current'} & set((n.attrs.get('class') or '').lower().split())
                       )]
            if len(current)!=1:
                continue
            wanted=str(int(current[0].text())+1)
            for node in parent.walk():
                if node.tag=='a' and node.text()==wanted:
                    next_url=_url(base,node.attrs.get('href'))
                    break
            if next_url: break
    return items,next_url
