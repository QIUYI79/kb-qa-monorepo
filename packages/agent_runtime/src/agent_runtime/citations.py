"""Citation helpers shared by Agent runners and business Agents."""
import re


def extract_citations(answer: str, n_hits: int) -> list[int]:
    numbers = {int(value) for value in re.findall(r"\[(\d+)\]", answer)}
    return sorted(number for number in numbers if 1 <= number <= n_hits)


def check_citations(answer: str, n_hits: int) -> list[int]:
    numbers = {int(value) for value in re.findall(r"\[(\d+)\]", answer)}
    return sorted(number for number in numbers if number < 1 or number > n_hits)