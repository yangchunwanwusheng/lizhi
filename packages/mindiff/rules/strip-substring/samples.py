def table_name(path, suffix=".csv"):
    name = path.strip(suffix)
    if not name:
        return "untitled"
    return name.lower()


def host(url, scheme="http://"):
    left = url.strip(scheme)
    if "/" in left:
        return left.split("/")[0]
    return left


def tag(text, mark="[x]"):
    body = text.strip(mark)
    if len(body) > 12:
        body = body[:12]
    return body
