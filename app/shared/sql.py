"""Parameter conversion for the native PostgreSQL adapter."""


def qmark_parameters(sql):
    # The native PostgreSQL test driver uses %-style parameters. Escape percents and replace
    # question-mark parameters only outside literals/comments/identifiers.
    result, quote, index = [], "", 0
    while index < len(sql):
        char = sql[index]
        if quote:
            result.append("%%" if char == "%" else char)
            if char == "\\" and index + 1 < len(sql):
                index += 1
                result.append("%%" if sql[index] == "%" else sql[index])
            elif char == quote:
                if index + 1 < len(sql) and sql[index + 1] == quote:
                    result.append(quote)
                    index += 1
                else:
                    quote = ""
        elif char in "'\"`":
            quote = char
            result.append(char)
        elif sql.startswith("--", index) or char == "#" or sql.startswith("/*", index):
            end = (
                sql.find("*/", index + 2) + 2 if char == "/" else sql.find("\n", index)
            )
            if end < index + 1:
                end = len(sql)
            result.append(sql[index:end].replace("%", "%%"))
            index = end - 1
        else:
            result.append("%s" if char == "?" else "%%" if char == "%" else char)
        index += 1
    return "".join(result)
