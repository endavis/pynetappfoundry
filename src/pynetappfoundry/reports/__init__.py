"""Report data-building: the library layer under the ``nf`` report commands.

The modules here read the cache and shape the data a report shows. They never import
``pynetappfoundry.cli``, ``click``, ``xlsxwriter`` or ``yattag``; progress and errors reach the
user through callbacks the command passes in. Rendering stays in
``pynetappfoundry.cli.commands.reports``.
"""
