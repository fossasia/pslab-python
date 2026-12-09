Installation
============

``pslab-python`` can be installed from PyPI:
::

    $ pip install pslab

On Linux, users in the ``dialout`` or ``uucp`` group already have serial
access. To install the bundled udev rule for PSLab v5 and v6, run:

.. code-block:: console

    $ sudo pslab install

An existing rule is kept unless you explicitly run
``sudo pslab install --force``. The bundled rule grants local users access to
matching PSLab devices. Use the serial-access group if you prefer to grant
access only to members of that group.

If ``pslab`` is unavailable from the administrator's PATH, copy the
`99-pslab.rules <https://github.com/fossasia/pslab-python/blob/main/pslab/99-pslab.rules>`__
file to ``/etc/udev/rules.d/`` instead. Reload the rules with
``sudo udevadm control --reload-rules`` and reconnect the device.

**Note**: pslab-python does not provide a graphical user interface.

To use a GUI, install the `PSLab app <https://github.com/fossasia/pslab-app>`__.

Dependencies
------------

``pslab-python`` requires `Python <http://python.org/download/>`__ version 3.6 or later.
