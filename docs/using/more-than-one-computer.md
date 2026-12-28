# More Than One Computer

Give each computer its own device name. Each one then gets its own sensor (`sensor.gsa_<device name>`), and the `Machine` and `OS` attributes show which computer a game is running on. Don't give two computers the same device name: they would share one sensor, and the idle computer would keep overwriting the one you're playing on.

In Gaming Status, add every computer's sensor to the same player under **Gaming Status Agent Sensors**. The player's Gaming Status Agent sensor then follows whichever computer is in a game, so playtime, history, and achievements stay together.
