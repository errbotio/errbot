from flask.app import Flask


class DynamicFlask(Flask):
    def _check_setup_finished(self, f_name: str) -> None:
        if f_name == "add_url_rule":
            return
        super()._check_setup_finished(f_name)


flask_app = DynamicFlask(__name__)
