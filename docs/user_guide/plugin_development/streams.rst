Streams
=======

Streams are file transfers. It can be used to store documents, index them, send generated content on the fly etc.

Waiting for incoming file transfers
-----------------------------------

The bot can be sent files from the users. You only have to implement the
:func:`~errbot.botplugin.BotPlugin.callback_stream` method on your plugin to be notified for new incoming file
transfer requests.

Note: not all backends supports this, check if it has been correctly implemented from the backend itself.

For example, getting the initiator of the transfer and the content, see :class:`~errbot.backends.base.Stream` for
more info about the various fields.

.. code-block:: python

    from errbot import BotPlugin, botcmd

    class PluginExample(BotPlugin):

        def callback_stream(self, stream):
            self.send(stream.identifier, "File request from :" + str(stream.identifier))
            stream.accept()
            self.send(stream.identifier, "Content:" + str(stream.fsource.read()))


Sending a file to a user or a room
----------------------------------


You can use :func:`~errbot.botplugin.BotPlugin.send_stream_request` to initiate a transfer:

.. code-block:: python

    stream = self.send_stream_request(
        msg.frm,
        open('/tmp/myfile.zip', 'rb'),
        name='bills.zip',
        stream_type='application/zip',
    )

The returned stream object can be used to monitor the progress of the transfer with `stream.status`, `stream.transfered` etc...
See :class:`~errbot.backends.base.Stream` for more details.

Sending a file as a threaded reply (experimental)
-------------------------------------------------

You can optionally pass ``in_reply_to=msg`` to :func:`~errbot.botplugin.BotPlugin.send_stream_request` to upload a file
as a reply to an existing message or thread on backends that support it (such as Slack v3, Mattermost, and Telegram):

.. code-block:: python

    import io
    from errbot import BotPlugin, botcmd

    class ReportPlugin(BotPlugin):
        @botcmd
        def report(self, msg, args):
            target = msg.frm.room if msg.is_group else msg.frm
            stream = self.send_stream_request(
                target,
                io.BytesIO(b"report contents\n"),
                name='report.txt',
                stream_type='text/plain',
                in_reply_to=msg,
            )

.. note::

    ``in_reply_to`` on :func:`~errbot.botplugin.BotPlugin.send_stream_request` is experimental. Backends that do not
    support threaded or reply file uploads fall back to sending the file without reply context. Because transfers may
    run asynchronously in a background thread, keep file handles open until transfer completes or pass an in-memory
    stream such as ``io.BytesIO``.

