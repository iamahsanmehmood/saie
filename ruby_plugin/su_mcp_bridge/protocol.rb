module SUMCPBridge
  # Counts up when a command changes its meaning, for example its units or what a value stands for.
  # It has to be the same number as in src/su_mcp_bridge/transport/ws_client.py.
  #   1  up to December 2026, '1.0' in the plugin: some tools used inches
  #   2  millimetres everywhere
  PROTOCOL_VERSION = 2

  module Protocol
    # These change nothing, and a caller needs them to find out what it talks to.
    ALWAYS = %w[ping hello].freeze

    # What to answer when a command comes from another protocol, nil when it fits.
    def self.problem(method, theirs)
      return if theirs == PROTOCOL_VERSION || ALWAYS.include?(method)

      newer = theirs.is_a?(Integer) && theirs > PROTOCOL_VERSION
      update = if newer
                 'Update the plugin: run scripts/install_plugin.ps1 (Windows) or ' \
                   'scripts/install_plugin.sh (macOS) from the SAIE folder, then close SketchUp ' \
                   'and open it again.'
               else
                 'Update the Python package: get the newest SAIE and run pip install again. A ' \
                   "program of your own has to send \"protocol_version\": #{PROTOCOL_VERSION} " \
                   'with every request, see docs/API_REFERENCE.md.'
               end
      "The SAIE Python package is #{newer ? 'newer' : 'older'} than the plugin in SketchUp, and " \
        "they would misunderstand each other, for example in units. #{method} was not run, and " \
        "the model is unchanged. #{update} (Protocol of the package: #{theirs || 'unknown'}, of " \
        "the plugin: #{PROTOCOL_VERSION}.)"
    end
  end
end
