style default:
    font "letra/Pobre.ttf"
    size 28

screen say(who, what):
    window:
        id "window"
        yalign 1.0
        vbox:
            if who is not None:
                text who id "who"
            text what id "what"

screen choice(items):
    vbox:
        align (.5, .5)
        for i in items:
            textbutton i.caption action i.action

screen notify(message):
    zorder 100
    text "[message!tq]" xalign 1.0
