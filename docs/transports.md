# Transports and bridges

The client protocol (protocol.md) needs a reliable, ordered byte stream. TCP is one. A serial line behind a WiFi modem is another, and so is a modem call that a dial-in gateway carries to the dial-in extension. Lines are as in protocol.md.

A server extension (adapters.md) is a separate process in the transport layer. It speaks one network protocol to players on one side and the core's extension channel on the other. The core never knows which network a player came from. The extension relays the player's answers to the core's sign-in questions (architecture.md, Identity and the extension channel).

Several extensions run on one server at once. A browser, a telnet terminal and a Mac running an old game program can sit at the same table.

Players whose machine has only a serial port can reach a parlor through a WiFi modem, a Unix login or the dial-in extension: [serial.md](serial.md).
