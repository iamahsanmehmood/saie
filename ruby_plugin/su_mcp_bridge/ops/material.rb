require_relative '../logger'

module SUMCPBridge
  module Ops
    # Material upsert + assign by ai_id. Centralizes material handling so
    # build scripts don't have to call `set_material` with hex strings every
    # time.
    module Material
      # The three numbers of "RRGGBB" or "#RRGGBB", or nil when it is neither.
      def self.rgb(text)
        digits = text.to_s.strip.delete_prefix("#")
        digits.scan(/../).map { |pair| pair.to_i(16) } if digits.match?(/\A\h{6}\z/)
      end

      def self.no_color(text)
        { "error" => "color_hex has to be six hex digits such as C08040, got #{text.inspect}" }
      end

      # Create or update a material by id.
      # Params:
      #   id          (str)  — material ai_id (also used as SketchUp material name)
      #   color_hex   (str)  — "RRGGBB", with or without a leading #
      #   alpha       (0..1) — optional, default 1.0
      def self.upsert(params)
        mat_id = params["id"] || params["ai_id"]
        color_hex = params["color_hex"]
        alpha = (params["alpha"] || 1.0).to_f

        return { "error" => "id is required" } unless mat_id
        return { "error" => "color_hex is required" } unless color_hex
        r, g, b = rgb(color_hex)
        return no_color(color_hex) unless b

        model = Sketchup.active_model
        mat = model.materials[mat_id] || model.materials.add(mat_id)

        mat.color = Sketchup::Color.new(r, g, b)
        mat.alpha = alpha if mat.respond_to?(:alpha=)

        { "id" => mat_id, "status" => "upserted", "rgb" => [r, g, b] }
      end

      # Assign a material to a list of entity ai_ids.
      def self.assign(params)
        target_ids = params["target_ids"] || []
        mat_id = params["material_id"]
        return { "error" => "material_id is required" } unless mat_id

        model = Sketchup.active_model
        mat = model.materials[mat_id]
        return { "error" => "Material not found: #{mat_id}" } unless mat

        applied = []
        missing = []
        target_ids.each do |ai_id|
          ent = SUMCPBridge::AI_ID.find(ai_id)
          if ent
            ent.material = mat
            applied << ai_id
          else
            missing << ai_id
          end
        end
        { "applied" => applied, "missing" => missing, "status" => "ok" }
      end
    end

    # Layer (Tag) upsert + assign.
    module Layer
      def self.upsert(params)
        name = params["id"] || params["name"]
        return { "error" => "id is required" } unless name
        model = Sketchup.active_model
        tag = model.layers[name] || model.layers.add(name)
        if params["color"]
          c = params["color"]
          tag.color = Sketchup::Color.new(c[0].to_i, c[1].to_i, c[2].to_i)
        end
        tag.visible = params["visible"] != false
        { "id" => name, "status" => "upserted" }
      end

      def self.assign(params)
        target_ids = params["target_ids"] || []
        layer_id = params["layer_id"]
        return { "error" => "layer_id is required" } unless layer_id

        model = Sketchup.active_model
        tag = model.layers[layer_id]
        return { "error" => "Layer not found: #{layer_id}" } unless tag

        applied = []
        target_ids.each do |ai_id|
          ent = SUMCPBridge::AI_ID.find(ai_id)
          if ent
            ent.layer = tag
            applied << ai_id
          end
        end
        { "applied" => applied, "status" => "ok" }
      end
    end
  end
end
