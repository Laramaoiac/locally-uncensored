define e = Character("Eileen", image="eileen", color="#c8ffc8")
define g = Character(_("The old guard"))
define narrator_name = "x"
default money = 5
image bg room = Solid("#336")

screen hud():
    vbox:
        text "Money: [money]"
        textbutton _("Open the door") action Notify("The door is \"locked\".")
        textbutton "Quit the game" action Quit(confirm=True)

label start:
    scene bg room
    show screen hud
    e "You've created a {b}new{/b} Ren'Py game,   [player_name]."
    "The room is dark."
    g "Who goes there?" (what_color="#f00")
    "Stranger" "I have [money] coins for you.\nTake them."
    e happy "It's only me."
    menu:
        "What should I do?"

        "Go to the kitchen":
            e "Smells good in here."
        "Stay here" if money > 3:
            $ renpy.notify("You stayed.")
            $ e("Said from Python, %s!" % "friend")
    $ x = 1
    """
    First paragraph of a long
    monologue.

    Second paragraph.
    """
    e "The end is near."
    extend " Or is it?"
    return
