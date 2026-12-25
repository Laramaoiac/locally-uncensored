init 1001 python:
    import time as _time
    config.auto_choice_delay = .3
    _p = {"t": 0, "vezes": 0}
    def _anota():
        for tag in ("say", "choice", "notify", "hud", "confirm"):
            s = renpy.get_screen(tag)
            if s:
                r = []
                def v(d):
                    if isinstance(d, renpy.text.text.Text):
                        r.append("".join(str(i) for i in d.text))
                s.visit_all(v)
                print("TELA " + tag + ": " + " | ".join(r).replace("\n", "\\n"))
    def _anda():
        if _time.time() - _p["t"] > .3:
            _p["t"] = _time.time() + (1 if not _p["t"] else 0)
            _anota()
            if _p.get("foto"):
                renpy.screenshot(_p["foto"])
            renpy.queue_event("dismiss")
    config.periodic_callbacks.append(_anda)
    def _cai(curto, longo, arq):
        import os
        print("QUEDA " + curto.strip().split("\n")[-1])
        os._exit(3)
    config.exception_handler = _cai
label main_menu:
    return
label before_main_menu:
    python:
        _p["vezes"] += 1
        if _p["vezes"] > 1:
            renpy.quit()
    return
