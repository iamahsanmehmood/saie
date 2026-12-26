require 'json'

module SUMCPBridge
  # Keeps the values an object was made from (wall_spec, openings_spec, roof_spec,
  # component_spec) on the object itself.
  #
  # SketchUp attributes hold numbers, text and flat lists, but no Hash: a Hash is
  # stored as nil and a list of Hashes as [nil]. So the values are kept as JSON text.
  module Spec
    DICT = "su_mcp_bridge"

    def self.write(entity, key, value)
      entity.set_attribute(DICT, key, JSON.generate(value))
    end

    # The stored values, or nil if there are none that can be used.
    def self.read(entity, key)
      raw = entity.get_attribute(DICT, key)
      return nil unless raw.is_a?(String)
      JSON.parse(raw)
    rescue JSON::ParserError
      nil
    end

    # The openings kept on a wall: always a list, without damaged entries.
    def self.openings(wall)
      list = read(wall, "openings_spec")
      list.is_a?(Array) ? list.select { |o| o.is_a?(Hash) } : []
    end
  end
end
