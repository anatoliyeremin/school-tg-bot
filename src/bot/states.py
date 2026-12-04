from aiogram.fsm.state import State, StatesGroup


class UploadStates(StatesGroup):
    waiting_excel_file = State()


class SettingsStates(StatesGroup):
    waiting_canteen_tables = State()


class ShortenedDayStates(StatesGroup):
    waiting_custom_params = State()


class SearchStates(StatesGroup):
    waiting_teacher_query = State()
