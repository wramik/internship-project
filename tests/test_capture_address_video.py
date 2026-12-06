from capture_address_video import address_tokens, address_matches


def test_german_street_name_normalization():
    assert address_tokens("Erica-Sinauer-Straße") == (
        "erica", "sinauer", "str"
    )


def test_abbreviated_street_name_normalization():
    assert address_tokens("Erica-Sinauer-Str.") == (
        "erica", "sinauer", "str"
    )


def test_street_suggestion_matches_with_city_suffix():
    assert address_matches(
        "Erica-Sinauer-Str., Freiburg",
        "Erica-Sinauer-Straße",
    )


def test_street_suggestion_matches_case_insensitively():
    assert address_matches(
        "ERICA-SINAUER-STR.",
        "Erica-Sinauer-Straße",
    )


def test_different_street_does_not_match():
    assert not address_matches(
        "Hauptstraße, Berlin",
        "Erica-Sinauer-Straße",
    )


def test_partial_street_name_does_not_match():
    assert not address_matches(
        "Erica-Sinauer",
        "Erica-Sinauer-Straße",
    )


def test_address_match_finds_target_inside_longer_text():
    assert address_matches(
        "Erica-Sinauer-Str. 12, 79100 Freiburg",
        "Erica-Sinauer-Straße",
    )


class FakeAddressField:
    def __init__(self):
        self.value = ""
        self.typed_characters = []

    async def click(self):
        pass

    async def press(self, key):
        if key == "Control+A":
            self.value = ""
        elif key == "Backspace":
            self.value = ""

    async def input_value(self):
        return self.value


class FakeKeyboard:
    def __init__(self, field):
        self.field = field

    async def type(self, character):
        self.field.typed_characters.append(character)

        # Имитируем автозаполнение сайта после первой буквы.
        if character == "E":
            self.field.value = "Erica-Sinauer-Str."
        else:
            self.field.value += character


class FakeAddressPage:
    def __init__(self, field):
        self.keyboard = FakeKeyboard(field)


async def no_wait(_):
    pass


def test_typing_stops_after_automatic_street_completion(monkeypatch):
    import asyncio
    import capture_address_video

    async def run_test():
        field = FakeAddressField()
        page = FakeAddressPage(field)

        monkeypatch.setattr(capture_address_video.asyncio, "sleep", no_wait)

        suggestion_selected = await capture_address_video.type_checkout_field(
            page,
            field,
            "Erica-Sinauer-Straße",
            "street",
        )

        assert field.value == "Erica-Sinauer-Str."
        assert field.typed_characters == ["E"]
        assert suggestion_selected is False

    asyncio.run(run_test())


class FakeStreetSuggestion:
    def __init__(self, field):
        self.field = field
        self.clicked = False

    async def click(self):
        self.clicked = True
        self.field.value = "Berlin"


def test_matching_suggestion_is_clicked(monkeypatch):
    import asyncio
    import capture_address_video

    async def run_test():
        field = FakeAddressField()
        page = FakeAddressPage(field)
        suggestion = FakeStreetSuggestion(field)

        async def find_suggestion(_page, _target):
            return suggestion

        monkeypatch.setattr(
            capture_address_video,
            "find_address_suggestion",
            find_suggestion,
        )
        monkeypatch.setattr(capture_address_video.asyncio, "sleep", no_wait)

        selected = await capture_address_video.type_checkout_field(
            page, field, "Berlin", "city"
        )

        assert selected is True
        assert suggestion.clicked is True
        assert field.value == "Berlin"

    asyncio.run(run_test())

class FakeDelayedCityField:
    def __init__(self):
        self.values = ["", "", "Berlin"]

    async def input_value(self):
        if self.values:
            return self.values.pop(0)
        return "Berlin"


def test_wait_for_delayed_city_autofill(monkeypatch):
    import asyncio
    import capture_address_video

    async def run_test():
        field = FakeDelayedCityField()

        monkeypatch.setattr(
            capture_address_video.asyncio,
            "sleep",
            no_wait,
        )

        result = await capture_address_video.wait_for_address_match(
            field,
            "Berlin",
        )

        assert result is True

    asyncio.run(run_test())
