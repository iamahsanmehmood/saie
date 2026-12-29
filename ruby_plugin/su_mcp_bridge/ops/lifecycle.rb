require 'tmpdir'
require_relative '../logger'

module SUMCPBridge
  module Ops
    module Lifecycle
      # Save the active model. If path is provided, save to that location.
      def self.save(params)
        model = Sketchup.active_model
        path = params["path"]
        begin
          if path && !path.empty?
            result = model.save(path)
          else
            result = model.save
          end
          Logger.info("Model saved: #{model.path}")
          { "status" => result ? "saved" : "save_failed", "path" => model.path }
        rescue => e
          Logger.error("lifecycle.save failed: #{e.message}")
          { "error" => "save failed: #{e.message}" }
        end
      end

      # Save model to a new path (Save As).
      def self.save_as(params)
        path = params["path"]
        return { "error" => "path is required for save_as" } unless path && !path.empty?
        
        model = Sketchup.active_model
        begin
          result = model.save(path)
          Logger.info("Model saved as: #{path}")
          { "status" => result ? "saved" : "save_failed", "path" => path }
        rescue => e
          Logger.error("lifecycle.save_as failed: #{e.message}")
          { "error" => "save_as failed: #{e.message}" }
        end
      end

      # Save a copy of the active model without changing its path, title, or modified state.
      def self.save_copy(params)
        path = params["path"]
        return { "error" => "path is required for save_copy" } unless path && !path.empty?

        model = Sketchup.active_model
        begin
          result = model.save_copy(path)
          Logger.info("Model copy saved: #{path}")
          { "status" => result ? "saved" : "save_failed", "path" => path }
        rescue => e
          Logger.error("lifecycle.save_copy failed: #{e.message}")
          { "error" => "save_copy failed: #{e.message}" }
        end
      end

      # Undo the last operation in SketchUp.
      def self.undo(_params = {})
        begin
          Sketchup.undo
          Logger.info("Undo executed")
          { "status" => "undone" }
        rescue => e
          Logger.error("ops.undo failed: #{e.message}")
          { "error" => "undo failed: #{e.message}" }
        end
      end

      # Create a new empty model.
      def self.new_file(params)
        refused = unsaved_changes(params)
        return refused if refused

        if one_model_only?
          Sketchup.active_model.close(true)  # File > New without a question
        else
          Sketchup.send_action("newDocument:")
        end
        Logger.info("New file created")
        { "status" => "new_file_created" }
      end

      # Open an existing .skp file.
      def self.open_file(params)
        path = params["path"]
        return { "error" => "path is required" } unless path && !path.empty?
        return { "error" => "File not found: #{path}" } unless File.exist?(path)
        
        # If it's already the active model, just return success
        model = Sketchup.active_model
        if model.path && File.expand_path(model.path).casecmp(File.expand_path(path)) == 0
          return { "status" => "already_open", "path" => model.path, "unsaved_changes" => model.modified? }
        end

        refused = unsaved_changes(params)
        return refused if refused

        make_way if one_model_only? && model.modified?
        Sketchup.open_file(path)
        forget_empty
        Logger.info("Opened file: #{path}")
        { "status" => "opened", "path" => path }
      end

      # Close SketchUp gracefully.
      def self.close(params)
        refused = unsaved_changes(params, closing: true)
        return refused if refused

        Logger.info("Closing SketchUp...")
        # Delay slightly so the response can be sent before closing
        UI.start_timer(0.5, false) do
          make_way if one_model_only? && Sketchup.active_model.modified?
          Sketchup.quit
        end
        { "status" => "closing" }
      end

      # Return information about the current model.
      def self.model_info(_params)
        model = Sketchup.active_model
        {
          "title"       => model.title,
          "path"        => model.path,
          "modified"    => model.modified?,
          "description" => model.description,
          "geo_location" => model.georeferenced? ? {
            "lat" => model.shadow_info["Latitude"],
            "lng" => model.shadow_info["Longitude"]
          } : nil,
          "units" => model.options["UnitsOptions"]["LengthUnit"],
          "entity_count" => model.entities.length,
          "component_definitions" => model.definitions.length,
          "materials_count" => model.materials.length,
          "layers_count" => model.layers.length
        }
      end

      # On Windows a new or opened model takes the place of the open one. On a Mac every
      # model has its own window, and the open one stays as it is.
      def self.one_model_only?
        Sketchup.platform == :platform_win
      end

      # The answer for a command that would lose changes, or nil when it may go on.
      # SAIE neither saves over the user's file nor throws changes away without being told to.
      def self.unsaved_changes(params, closing: false)
        return nil if params["discard_changes"] == true || !(closing || one_model_only?)

        model = Sketchup.active_model
        return nil if model.nil? || !model.modified? || nothing_in?(model)

        path = model.path.to_s
        what = path.empty? ? "The open model was never saved" : "SketchUp reports unsaved changes in #{path}"
        {
          "status" => "unsaved_changes",
          "path"   => path,
          "error"  => "#{what}. Nothing was done. Save it first, or send discard_changes to lose the " \
                      "changes, but only when the user has said so. Some extensions change every model " \
                      "as it opens, so this can also be a file that nobody touched."
        }
      end

      # A new model that nobody drew in. Extensions may have added tags and materials to it.
      def self.nothing_in?(model)
        model.path.to_s.empty? && [model.entities, model.definitions, model.pages].all? { |list| list.length.zero? }
      end

      # Gives up the open model, so that SketchUp can open another file or quit without a question.
      #
      # An extension may change the new, empty model at once, and then SketchUp asks whether to
      # save that. So the empty one is saved to a temporary file, without the unused tags and
      # materials that would raise the question "Purge Unused?".
      def self.make_way
        Sketchup.active_model.close(true)
        empty = Sketchup.active_model
        return unless empty && empty.modified? && nothing_in?(empty)

        [empty.materials, empty.layers, empty.styles].each(&:purge_unused)
        forget_empty
        empty.save(empty_file)
      end

      # One file for all, so that quitting leaves at most one small file behind.
      def self.empty_file
        File.join(Dir.tmpdir, "saie_empty_model.skp")
      end

      # SketchUp holds the file for as long as it is the open model.
      def self.forget_empty
        # SketchUp writes a backup (.skb) beside every file that it saves
        [empty_file, empty_file.sub(/skp\z/, "skb")].each { |file| File.delete(file) if File.exist?(file) }
      rescue SystemCallError
        nil
      end
    end
  end
end
